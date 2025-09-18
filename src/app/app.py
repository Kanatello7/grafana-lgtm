from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.trace import Status, StatusCode
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
)

from opentelemetry import metrics
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import (
    ConsoleMetricExporter,
    PeriodicExportingMetricReader,
)

import logging
from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor, ConsoleLogExporter
from opentelemetry._logs import set_logger_provider, get_logger

from fastapi import FastAPI
import uvicorn

OTEL_COLLECTOR_ENDPOINT = "0.0.0.0:4317"
# Setting up Resource 
resource = Resource.create(attributes={
    SERVICE_NAME: "my-service"
})

# Setting up Tracer
tracerProvider = TracerProvider(resource=resource)
processor = BatchSpanProcessor(OTLPSpanExporter(endpoint=OTEL_COLLECTOR_ENDPOINT))
tracerProvider.add_span_processor(processor)
trace.set_tracer_provider(tracerProvider)
tracer = trace.get_tracer("tracer")

# Setting up Metrics 
metric_reader = PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=OTEL_COLLECTOR_ENDPOINT))
meterProvider  = MeterProvider(resource=resource, metric_readers=[metric_reader])
metrics.set_meter_provider(meterProvider )
meter = metrics.get_meter("meter")

work_counter = meter.create_counter(
    "work.counter", unit="1", description="Counts the amount of work done"
)

# Setting up Logging
logProvider = LoggerProvider()
processor = BatchLogRecordProcessor(OTLPLogExporter(endpoint=OTEL_COLLECTOR_ENDPOINT))
logProvider.add_log_record_processor(processor)
# Setting global default logger provider
set_logger_provider(logProvider)

logger = get_logger(__name__)
handler = LoggingHandler(level=logging.INFO, logger_provider=logProvider)
logging.basicConfig(handlers=[handler], level=logging.INFO)

logger = logging.getLogger("app_log")

app = FastAPI()

@app.get("/logs")
def do_logs():
    logging.info("Function started")
    return {"status": "ok"}

@app.get("/traces")
def do_work():
    with tracer.start_as_current_span("parent") as parent:
        # do some work that 'parent' tracks
        parent.set_attribute("method", "get")
        parent.add_event("Hello world")
        print("doing some work...")
        # Create a nested span to track nested work
        with tracer.start_as_current_span("child") as child:
            # do some work that 'child' tracks
            print("doing some nested work...")
            logger.info("nested span work")
            # the nested span is closed when it's out of scope
            try:
                print(1/ 0)
            except ZeroDivisionError as ex:
                child.set_status(Status(StatusCode.ERROR))
                child.record_exception(ex)
                logger.exception(str(ex))
        # This span is also closed when it goes out of scope

if __name__ == "__main__":
    uvicorn.run("app:app", port=8003)