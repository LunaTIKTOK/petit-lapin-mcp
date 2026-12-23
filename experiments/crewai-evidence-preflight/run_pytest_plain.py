import inspect
import sys
from functools import wraps
from unittest.mock import patch

from rich.console import Console

_original = Console.__init__
_signature = inspect.signature(_original)

@wraps(_original)
def _plain_console(self, *args, **kwargs):
    bound = _signature.bind_partial(self, *args, **kwargs)
    bound.arguments.update(force_terminal=False, color_system=None, legacy_windows=False)
    if 'force_interactive' in _signature.parameters:
        bound.arguments['force_interactive'] = False
    return _original(*bound.args, **bound.kwargs)

if __name__ == '__main__':
    with patch.object(Console, '__init__', _plain_console):
        import pytest
        raise SystemExit(pytest.main(sys.argv[1:]))
