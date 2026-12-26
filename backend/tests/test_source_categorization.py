from agents.extractor_plugin import classify_source_type

def test_standards_body_categorization():
    assert classify_source_type("https://www.nist.gov/itl") == "Standards Body"
    assert classify_source_type("https://ietf.org/rfc/rfc9000.txt") == "Standards Body"
    assert classify_source_type("http://w3.org/") == "Standards Body"

def test_think_tank_categorization():
    assert classify_source_type("https://www.oecd.org/sti/ai") == "Think Tank"
    assert classify_source_type("https://brookings.edu/research") == "Think Tank"

def test_academic_categorization():
    assert classify_source_type("https://arxiv.org/abs/1234.5678") == "Academic"
    assert classify_source_type("https://sciencedirect.com/science/article") == "Academic"
    assert classify_source_type("https://bair.berkeley.edu") == "Academic"
    assert classify_source_type("https://nature.com/articles/s41586") == "Academic"

def test_government_categorization():
    assert classify_source_type("https://www.whitehouse.gov/ostp/") == "Government"
    assert classify_source_type("https://darpa.mil/") == "Government"
    assert classify_source_type("https://digital-strategy.ec.europa.eu/") == "Government"
    
def test_industry_research_categorization():
    assert classify_source_type("https://research.google/pubs/") == "Industry Research"
    assert classify_source_type("https://openai.com/research") == "Industry Research"
    assert classify_source_type("https://microsoft.com/en-us/research/project/") == "Industry Research"
    assert classify_source_type("https://huggingface.co/papers/2401.0123") == "Industry Research"

def test_corporate_blog_categorization():
    assert classify_source_type("https://blog.google/technology/ai/") == "Corporate Blog"
    assert classify_source_type("https://engineering.fb.com/") == "Corporate Blog"
    assert classify_source_type("https://netflixtechblog.com/") == "Corporate Blog"
    
def test_news_categorization():
    assert classify_source_type("https://www.reuters.com/technology") == "News"
    assert classify_source_type("https://techcrunch.com/2024/01/01/news") == "News"

def test_community_categorization():
    assert classify_source_type("https://www.reddit.com/r/MachineLearning/") == "Community"
    assert classify_source_type("https://huggingface.co/datasets") == "Community"
    assert classify_source_type("https://github.com/torvalds/linux") == "Community"

def test_other_categorization():
    assert classify_source_type("https://www.example.com/random") == "Other"
    assert classify_source_type("https://joesblog.net") == "Other"
