"""gRPC aio server builder with health check, reflection, OTel, and JWT auth interceptors."""

from __future__ import annotations

import grpc
from cv import cv_service_pb2, cv_service_pb2_grpc
from grpc_health.v1 import health, health_pb2, health_pb2_grpc
from grpc_reflection.v1alpha import reflection
from opentelemetry import trace

from cv_service.api.grpc.servicer import CvServiceServicer
from cv_service.infrastructure.auth import AuthServerInterceptor, JwtVerifier
from cv_service.infrastructure.telemetry import OTelServerInterceptor

DEFAULT_MAX_CV_FILE_BYTES = 5 * 1024 * 1024
GRPC_RECEIVE_OVERHEAD_BYTES = 1 * 1024 * 1024


def build_grpc_server(
    *,
    servicer: CvServiceServicer,
    jwt_verifier: JwtVerifier,
    port: int,
    tracer: trace.Tracer | None = None,
    max_file_bytes: int = DEFAULT_MAX_CV_FILE_BYTES,
) -> tuple[grpc.aio.Server, int]:
    """Create and configure the gRPC aio server, binding to [::]:port."""
    interceptors: list[grpc.aio.ServerInterceptor] = [
        OTelServerInterceptor(tracer=tracer),
        AuthServerInterceptor(verifier=jwt_verifier),
    ]
    options = [
        ("grpc.max_receive_message_length", max_file_bytes + GRPC_RECEIVE_OVERHEAD_BYTES),
    ]
    server = grpc.aio.server(interceptors=interceptors, options=options)

    cv_service_pb2_grpc.add_CvServiceServicer_to_server(servicer, server)  # type: ignore[no-untyped-call]

    health_servicer = health.aio.HealthServicer()
    health_pb2_grpc.add_HealthServicer_to_server(health_servicer, server)
    service_names = (
        cv_service_pb2.DESCRIPTOR.services_by_name["CvService"].full_name,
        health.SERVICE_NAME,
        reflection.SERVICE_NAME,
    )
    reflection.enable_server_reflection(service_names, server)

    bound_port = server.add_insecure_port(f"[::]:{port}")

    # Mark services as SERVING
    server._health_servicer = health_servicer
    return server, bound_port


async def mark_serving(server: grpc.aio.Server) -> None:
    health_servicer = getattr(server, "_health_servicer", None)
    if health_servicer is not None:
        await health_servicer.set("", health_pb2.HealthCheckResponse.SERVING)
        await health_servicer.set("cv.CvService", health_pb2.HealthCheckResponse.SERVING)
