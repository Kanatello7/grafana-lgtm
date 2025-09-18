import logging
import time
import random
from typing import Optional
from contextlib import asynccontextmanager
import asyncio

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# OpenTelemetry imports
from opentelemetry import trace, metrics
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.logging import LoggingInstrumentor
from opentelemetry.instrumentation.requests import RequestsInstrumentor
from opentelemetry.trace import Status, StatusCode
from opentelemetry.metrics import get_meter
from opentelemetry._logs import set_logger_provider

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Service configuration
SERVICE_NAME = "fastapi-otel-demo"
SERVICE_VERSION = "1.0.0"
OTEL_COLLECTOR_ENDPOINT = "otel-collector:4317"  # gRPC endpoint

# Create resource identifying the service
resource = Resource.create({
    "service.name": SERVICE_NAME,
    "service.version": SERVICE_VERSION,
    "service.instance.id": "instance-1",
    "deployment.environment": "development",
})

# Initialize tracing
trace_provider = TracerProvider(resource=resource)
trace.set_tracer_provider(trace_provider)

# Configure trace exporter
otlp_trace_exporter = OTLPSpanExporter(
    endpoint=OTEL_COLLECTOR_ENDPOINT,
    insecure=True,
)
span_processor = BatchSpanProcessor(otlp_trace_exporter)
trace_provider.add_span_processor(span_processor)

# Get tracer
tracer = trace.get_tracer(__name__)

# Initialize metrics
metric_reader = PeriodicExportingMetricReader(
    exporter=OTLPMetricExporter(
        endpoint=OTEL_COLLECTOR_ENDPOINT,
        insecure=True,
    ),
    export_interval_millis=5000,  # Export every 5 seconds
)

meter_provider = MeterProvider(
    resource=resource,
    metric_readers=[metric_reader],
)
metrics.set_meter_provider(meter_provider)

# Get meter
meter = get_meter(__name__)

# Create metrics instruments
request_counter = meter.create_counter(
    name="http_requests_total",
    description="Total number of HTTP requests",
    unit="1",
)

request_duration = meter.create_histogram(
    name="http_request_duration_seconds",
    description="HTTP request duration in seconds",
    unit="s",
)

active_requests = meter.create_up_down_counter(
    name="http_requests_active",
    description="Number of active HTTP requests",
    unit="1",
)

# Initialize logging with OpenTelemetry
logger_provider = LoggerProvider(resource=resource)
set_logger_provider(logger_provider)

# Configure log exporter
otlp_log_exporter = OTLPLogExporter(
    endpoint=OTEL_COLLECTOR_ENDPOINT,
    insecure=True,
)
log_processor = BatchLogRecordProcessor(otlp_log_exporter)
logger_provider.add_log_record_processor(log_processor)

# Add OpenTelemetry handler to Python logging
handler = LoggingHandler(level=logging.INFO, logger_provider=logger_provider)
logging.getLogger().addHandler(handler)

# Instrument logging
LoggingInstrumentor().instrument()

# Pydantic models
class Item(BaseModel):
    name: str
    price: float
    description: Optional[str] = None

class User(BaseModel):
    username: str
    email: str
    full_name: Optional[str] = None

# Lifespan context manager for startup/shutdown
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    logger.info("Starting FastAPI application with OpenTelemetry", 
                extra={"service": SERVICE_NAME, "version": SERVICE_VERSION})
    yield
    # Shutdown
    logger.info("Shutting down FastAPI application")
    trace_provider.shutdown()
    meter_provider.shutdown()
    logger_provider.shutdown()

# Create FastAPI app
app = FastAPI(
    title="FastAPI with OpenTelemetry",
    version=SERVICE_VERSION,
    lifespan=lifespan
)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Custom middleware for metrics
@app.middleware("http")
async def metrics_middleware(request: Request, call_next):
    start_time = time.time()
    
    # Increment active requests
    active_requests.add(1, {"method": request.method, "endpoint": request.url.path})
    
    try:
        response = await call_next(request)
        
        # Record metrics
        duration = time.time() - start_time
        request_counter.add(
            1,
            {
                "method": request.method,
                "endpoint": request.url.path,
                "status_code": str(response.status_code),
            }
        )
        request_duration.record(
            duration,
            {
                "method": request.method,
                "endpoint": request.url.path,
                "status_code": str(response.status_code),
            }
        )
        
        return response
    finally:
        # Decrement active requests
        active_requests.add(-1, {"method": request.method, "endpoint": request.url.path})

# Instrument FastAPI
FastAPIInstrumentor.instrument_app(app)

# Instrument requests library (if you make external HTTP calls)
RequestsInstrumentor().instrument()

# Routes
@app.get("/")
async def root():
    """Root endpoint"""
    with tracer.start_as_current_span("root_handler") as span:
        span.set_attribute("endpoint", "/")
        logger.info("Root endpoint accessed")
        return {"message": "FastAPI with OpenTelemetry", "service": SERVICE_NAME}

@app.get("/health")
async def health_check():
    """Health check endpoint"""
    logger.info("Health check performed")
    return {"status": "healthy", "service": SERVICE_NAME}

@app.get("/items/{item_id}")
async def get_item(item_id: int, q: Optional[str] = None):
    """Get item by ID"""
    with tracer.start_as_current_span("get_item_handler") as span:
        span.set_attribute("item.id", item_id)
        span.set_attribute("query", q or "none")
        
        logger.info(f"Fetching item with ID: {item_id}", extra={"item_id": item_id, "query": q})
        
        # Simulate some processing
        await simulate_work()
        
        if item_id > 100:
            logger.error(f"Item not found: {item_id}", extra={"item_id": item_id})
            span.set_status(Status(StatusCode.ERROR, "Item not found"))
            raise HTTPException(status_code=404, detail="Item not found")
        
        result = {"item_id": item_id, "name": f"Item {item_id}", "q": q}
        logger.info(f"Successfully retrieved item: {item_id}")
        return result

@app.post("/items/")
async def create_item(item: Item):
    """Create a new item"""
    with tracer.start_as_current_span("create_item_handler") as span:
        span.set_attribute("item.name", item.name)
        span.set_attribute("item.price", item.price)
        
        logger.info(f"Creating new item: {item.name}", extra={"item": item.dict()})
        
        # Simulate database operation
        with tracer.start_as_current_span("database_insert"):
            await simulate_database_operation()
        
        logger.info(f"Item created successfully: {item.name}")
        return {"message": "Item created", "item": item}

@app.post("/users/")
async def create_user(user: User):
    """Create a new user"""
    with tracer.start_as_current_span("create_user_handler") as span:
        span.set_attribute("user.username", user.username)
        span.set_attribute("user.email", user.email)
        
        logger.info(f"Creating new user: {user.username}", 
                   extra={"username": user.username, "email": user.email})
        
        # Simulate user creation
        await simulate_work()
        
        logger.info(f"User created successfully: {user.username}")
        return {"message": "User created", "user": user}

@app.get("/error")
async def trigger_error():
    """Endpoint to trigger an error for testing"""
    with tracer.start_as_current_span("error_handler") as span:
        logger.warning("Error endpoint accessed - this will fail")
        
        try:
            # Simulate an error
            raise ValueError("This is a test error")
        except Exception as e:
            logger.error(f"Error occurred: {str(e)}", exc_info=True)
            span.record_exception(e)
            span.set_status(Status(StatusCode.ERROR, str(e)))
            raise HTTPException(status_code=500, detail=str(e))

@app.get("/slow")
async def slow_endpoint():
    """Endpoint with variable latency for testing"""
    with tracer.start_as_current_span("slow_handler") as span:
        delay = random.uniform(0.5, 3.0)
        span.set_attribute("delay_seconds", delay)
        
        logger.info(f"Slow endpoint called with delay: {delay:.2f}s")
        
        await asyncio.sleep(delay)
        
        logger.info(f"Slow endpoint completed after {delay:.2f}s")
        return {"message": "Slow response", "delay_seconds": delay}

@app.get("/chain")
async def chain_operations():
    """Endpoint demonstrating nested spans"""
    with tracer.start_as_current_span("chain_operations") as span:
        logger.info("Starting chain of operations")
        
        # Step 1: Fetch data
        with tracer.start_as_current_span("fetch_data"):
            logger.info("Fetching data...")
            await simulate_work(0.2)
        
        # Step 2: Process data
        with tracer.start_as_current_span("process_data"):
            logger.info("Processing data...")
            await simulate_work(0.3)
        
        # Step 3: Store results
        with tracer.start_as_current_span("store_results"):
            logger.info("Storing results...")
            await simulate_database_operation()
        
        logger.info("Chain of operations completed")
        return {"message": "Chain completed successfully"}

# Helper functions
async def simulate_work(duration: float = 0.1):
    """Simulate some async work"""
    import asyncio
    await asyncio.sleep(duration)

async def simulate_database_operation():
    """Simulate a database operation with variable latency"""
    with tracer.start_as_current_span("db_operation") as span:
        delay = random.uniform(0.01, 0.1)
        span.set_attribute("db.operation", "insert")
        span.set_attribute("db.latency", delay)
        
        await simulate_work(delay)
        
        # Simulate occasional slow queries
        if random.random() < 0.1:
            logger.warning("Slow database query detected", extra={"latency": delay})

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8003)