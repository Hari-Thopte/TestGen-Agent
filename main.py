"""Convenient CLI entry point for TestGen Agent demos."""

from app import main
from dotenv import load_dotenv
load_dotenv()

if __name__ == "__main__":
    raise SystemExit(main())
