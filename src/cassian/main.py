import uvicorn


def main() -> None:
    # A container must listen on every interface for a Kubernetes Service to
    # reach it; 127.0.0.1 is visible only inside the API container itself.
    uvicorn.run(
        "cassian.app:create_app", factory=True, host="0.0.0.0", port=8000
    )
