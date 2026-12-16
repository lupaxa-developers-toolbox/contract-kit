"""Sphinx directive that renders contract documentation from source.

Add ``lupaxa.contract_kit.sphinx_ext`` to the Sphinx ``extensions`` list, then use:

.. code-block:: rst

   .. contractkit:: path/to/module.py

Sphinx and docutils are imported when the extension is set up. Contract Kit does not require them at runtime.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from lupaxa.contract_kit.discover import scan_path
from lupaxa.contract_kit.reports import render_documentation
from lupaxa.contract_kit.version import __version__


def contract_documentation(path: str) -> str:
    """Return reStructuredText for the contracts discovered in ``path``."""
    return render_documentation(scan_path(Path(path)), "rst")


def setup(app: object) -> dict[str, object]:
    """Register the ``contractkit`` directive."""
    from docutils import nodes
    from docutils.parsers.rst import Directive

    class ContractKitDirective(Directive):
        required_arguments = 1
        optional_arguments = 0
        final_argument_whitespace = True
        has_content = False

        def run(self) -> list[nodes.Node]:  # type: ignore[name-defined]
            text = contract_documentation(self.arguments[0])
            return [nodes.literal_block(text, text)]

    cast(Any, app).add_directive("contractkit", ContractKitDirective)
    return {"version": __version__, "parallel_read_safe": True}
