"""Standalone FastAPI entry point for the US Demographic Portal federal API."""

from fastapi import FastAPI
from .routers import sources

app = FastAPI(title="US Demographic Portal (Federal Dissemination API)")
app.include_router(sources.router)
