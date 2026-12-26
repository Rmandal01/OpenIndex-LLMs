"""Checking the arguments a model gives to a built-in tool."""

from pydantic import ValidationError


def problem(e: ValidationError) -> str:
    """What is wrong with the arguments, in words the model can act on."""
    return "; ".join(f"{'.'.join(map(str, x['loc'])) or 'arguments'}: {x['msg']}" for x in e.errors())
