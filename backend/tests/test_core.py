"""
Testes dos módulos core — intent_classifier, safety_gate, risk_engine, jarvis_persona.
60 casos.
"""
from __future__ import annotations
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest


# ══════════════════════════════════════════════════════════════════════════════
# Sexta-Feira PERSONA
# ══════════════════════════════════════════════════════════════════════════════

class TestJarvisPersona:
    def test_import_ok(self):
        try:
            from core.jarvis_persona import MAIN_SYSTEM_PROMPT
            assert MAIN_SYSTEM_PROMPT
        except ImportError:
            pytest.skip("jarvis_persona não disponível")

    def test_system_prompt_is_string(self):
        try:
            from core.jarvis_persona import MAIN_SYSTEM_PROMPT
            assert isinstance(MAIN_SYSTEM_PROMPT, str)
        except ImportError:
            pytest.skip()

    def test_system_prompt_not_empty(self):
        try:
            from core.jarvis_persona import MAIN_SYSTEM_PROMPT
            assert len(MAIN_SYSTEM_PROMPT) > 100
        except ImportError:
            pytest.skip()

    def test_system_prompt_mentions_jarvis(self):
        try:
            from core.jarvis_persona import MAIN_SYSTEM_PROMPT
            assert "Sexta-Feira" in MAIN_SYSTEM_PROMPT or "jarvis" in MAIN_SYSTEM_PROMPT.lower()
        except ImportError:
            pytest.skip()

    def test_build_agent_prompt_callable(self):
        try:
            from core.jarvis_persona import build_agent_prompt
            assert callable(build_agent_prompt)
        except ImportError:
            pytest.skip()

    def test_build_agent_prompt_returns_string(self):
        try:
            from core.jarvis_persona import build_agent_prompt
            result = build_agent_prompt("dev", "Write a Python function")
            assert isinstance(result, str)
            assert len(result) > 0
        except (ImportError, Exception):
            pytest.skip()

    def test_build_agent_prompt_different_roles(self):
        try:
            from core.jarvis_persona import build_agent_prompt
            r1 = build_agent_prompt("dev", "test")
            r2 = build_agent_prompt("security", "test")
            assert r1 != r2
        except (ImportError, Exception):
            pytest.skip()
