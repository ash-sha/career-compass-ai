"""Start the complete Career Compass app on IPv4 loopback only."""

import argparse

import uvicorn


def main():
    """Allow a local port override while keeping the bind address fixed."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    uvicorn.run("local_app.api:app", host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
