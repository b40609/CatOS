"""Exercise the old client protocol against in-memory fakes only.

Patch the two client call sites, never okx_shared or its network guard.
The paper acceptance suite does not use this fixture.
"""
import unittest
from unittest.mock import patch


def setUpModule():
    for client in ("catos.okx_demo", "catos_lite.okx_demo_client"):
        unittest.enterModuleContext(patch(client + ".check_public_request", return_value=None))
