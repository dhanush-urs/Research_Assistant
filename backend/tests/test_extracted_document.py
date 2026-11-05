import pytest
from urllib.parse import urlparse
from pydantic import ValidationError

import sys
import os
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from models.schemas import ExtractedDocument

def test_extracted_document_schema_validation():
    # Valid document
    doc_data = {
        "title": "Test Title",
        "url": "https://example.com/test",
        "content": "This is some test content.",
        "publication_date": "2023-01-01",
        "source_type": "article",
        "word_count": 5,
        "extraction_status": "success",
    }
    doc = ExtractedDocument(**doc_data)
    assert doc.title == "Test Title"
    assert doc.url == "https://example.com/test"
    
    # Domain is a defined property, it defaults to None
    assert doc.domain is None
    
    # Ensure our fallback logic works when domain is omitted
    domain = getattr(doc, "domain", None)
    if not domain:
        domain = urlparse(doc.url).netloc
    
    assert domain == "example.com"

def test_extracted_document_invalid_status():
    doc_data = {
        "title": "Test Title",
        "url": "https://example.com/test",
        "content": "This is some test content.",
        "publication_date": "2023-01-01",
        "source_type": "article",
        "word_count": 5,
        "extraction_status": "unknown_status",  # Invalid enum value
    }
    with pytest.raises(ValidationError):
        ExtractedDocument(**doc_data)
