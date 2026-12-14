import logging

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from ..errors import StorageError
from .routes import router

logger = logging.getLogger(__name__)

DESCRIPTION = (
    "HTTP-інтерфейс для пошуку, перегляду статистики та додавання книг у сховище BookTracker."
)


def create_app() -> FastAPI:
    """Фабрика застосунку: зручно для тестів і для різних конфігурацій."""
    application = FastAPI(
        title="BookTracker API",
        version="0.1.0",
        description=DESCRIPTION,
    )
    application.include_router(router)

    @application.exception_handler(StorageError)
    def storage_is_unavailable(request: Request, exc: StorageError) -> JSONResponse:
        """Збій сховища – це 503, а не 500: клієнту варто спробувати пізніше."""
        logger.error("сховище недоступне: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": "сховище тимчасово недоступне"},
        )

    return application


app = create_app()
