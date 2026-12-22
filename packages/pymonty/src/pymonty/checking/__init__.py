"""Static type checking for the sandbox, as ``checkout(type_check=True)`` runs it.

``TypeChecker`` accumulates the snippets a session ran and checks each new one in their
context; a snippet that fails never runs and never joins the context. The diagnostics come back
rendered in one of ty's formats (see :mod:`pymonty.checking.render`), which is what
``MontyTypingError`` carries.
"""

from __future__ import annotations

from pymonty.checking.checker import Signature, TypeChecker
from pymonty.checking.diagnostics import Diagnostic, Label, Span
from pymonty.checking.render import FORMATS, render

__all__ = ["FORMATS", "Diagnostic", "Label", "Signature", "Span", "TypeChecker", "render"]
