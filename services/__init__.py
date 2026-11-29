"""Service layer for the Flask rewrite.

The old UI mixed rendering with business logic. These modules keep the
domain logic pure — they return plain, JSON-safe dictionaries that both the
Jinja templates and the JSON API can render.
"""
