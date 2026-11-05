import pytest

@pytest.fixture(autouse=True)
def mock_sentence_transformer(monkeypatch):
    class MockModel:
        def __init__(self, *args, **kwargs):
            pass
        def encode(self, sentences, *args, **kwargs):
            if isinstance(sentences, str):
                return [0.1] * 384
            return [[0.1] * 384 for _ in sentences]
            
    import sys
    try:
        import sentence_transformers
        monkeypatch.setattr(sentence_transformers, "SentenceTransformer", MockModel)
    except ImportError:
        pass

import graph.workflow_plugin
graph.workflow_plugin.TIMEOUTS = {k: 1 for k in graph.workflow_plugin.TIMEOUTS}

@pytest.fixture(autouse=True)
def patch_claim_verifier_embedder(monkeypatch):
    class MockModel:
        def __init__(self, *args, **kwargs):
            pass
        def encode(self, sentences, *args, **kwargs):
            if isinstance(sentences, str):
                return [0.1] * 384
            return [[0.1] * 384 for _ in sentences]
    import agents.claim_verifier_plugin
    monkeypatch.setattr(agents.claim_verifier_plugin, "SentenceTransformer", MockModel)
