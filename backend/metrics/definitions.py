"""
Canonical Metric Definitions - Single source of truth for all metrics.
"""
from typing import Dict, Any, Optional
from dataclasses import dataclass, field

@dataclass
class MetricDefinition:
    """Definition of a canonical metric"""
    name: str
    description: str
    formula: str
    numerator_field: str
    denominator_field: Optional[str] = None
    unit: str = "count"
    display_format: str = "{value}"  # e.g., "{value}%", "{value:.1f}%"
    unavailable_value: str = "N/A"  # What to show when metric cannot be calculated
    
    def compute(self, data: Dict[str, Any]) -> Any:
        """Compute metric from data dictionary"""
        try:
            numerator = data.get(self.numerator_field, 0)
            if self.denominator_field:
                denominator = data.get(self.denominator_field, 0)
                if denominator == 0:
                    return self.unavailable_value
                if self.unit == "percentage":
                    return (numerator / denominator) * 100
                return numerator / denominator
            return numerator
        except (KeyError, TypeError, ZeroDivisionError):
            return self.unavailable_value


# Canonical Metric Registry
CANONICAL_METRICS = {
    "sources_found": MetricDefinition(
        name="Sources Found",
        description="Total sources returned by search",
        formula="search.sources.length",
        numerator_field="sources_found",
        unit="count",
        display_format="{value}"
    ),
    "sources_extracted": MetricDefinition(
        name="Sources Extracted",
        description="Documents successfully extracted",
        formula="extraction.total_successful",
        numerator_field="sources_extracted",
        unit="count",
        display_format="{value}"
    ),
    "valid_sources": MetricDefinition(
        name="Valid Sources Used",
        description="Sources that passed fact-checking",
        formula="fact_check.documents[status=passed].length",
        numerator_field="valid_sources",
        unit="count",
        display_format="{value}"
    ),
    "rejected_sources": MetricDefinition(
        name="Rejected Sources",
        description="Sources rejected during fact-checking",
        formula="fact_check.documents[status=rejected].length",
        numerator_field="rejected_sources",
        unit="count",
        display_format="{value}"
    ),
    "claims_extracted": MetricDefinition(
        name="Claims Extracted",
        description="Atomic claims extracted from documents",
        formula="extracted_claims.total_extracted",
        numerator_field="claims_extracted",
        unit="count",
        display_format="{value}"
    ),
    "claims_verified": MetricDefinition(
        name="Claims Verified",
        description="Claims verified against sources",
        formula="claims.verified_claims.length",
        numerator_field="claims_verified",
        unit="count",
        display_format="{value}"
    ),
    "evidence_nodes": MetricDefinition(
        name="Evidence Nodes",
        description="Nodes in evidence graph",
        formula="evidence_graph.claim_nodes.length + evidence_graph.source_nodes.length",
        numerator_field="evidence_nodes",
        unit="count",
        display_format="{value}"
    ),
    "evidence_edges": MetricDefinition(
        name="Evidence Edges",
        description="Edges in evidence graph",
        formula="evidence_graph.edges.length",
        numerator_field="evidence_edges",
        unit="count",
        display_format="{value}"
    ),
    "clusters": MetricDefinition(
        name="Clusters",
        description="Topic clusters in evidence graph",
        formula="evidence_graph.topic_nodes.length",
        numerator_field="clusters",
        unit="count",
        display_format="{value}"
    ),
    "findings": MetricDefinition(
        name="Findings",
        description="Analyst findings generated",
        formula="analysis.consensus_findings.length + analysis.conflicting_findings.length + analysis.emerging_trends.length",
        numerator_field="findings",
        unit="count",
        display_format="{value}"
    ),
    "confidence": MetricDefinition(
        name="Average Confidence",
        description="Mean confidence of findings",
        formula="analysis.average_confidence",
        numerator_field="confidence",
        unit="percentage",
        display_format="{value:.1f}%"
    ),
    "diversity": MetricDefinition(
        name="Source Diversity",
        description="Diversity of source types",
        formula="unique source_types / total sources",
        numerator_field="diversity_numerator",
        denominator_field="diversity_denominator",
        unit="percentage",
        display_format="{value:.1f}%"
    ),
    "evidence_coverage": MetricDefinition(
        name="Evidence Coverage",
        description="Percentage of claims with supporting evidence",
        formula="verified_claims / claim_nodes",
        numerator_field="claims_verified",
        denominator_field="total_claim_nodes",
        unit="percentage",
        display_format="{value:.1f}%",
        unavailable_value="N/A"
    ),
    "hallucination_score": MetricDefinition(
        name="Hallucination Score",
        description="Percentage of unrelated content in report",
        formula="validation.unrelated_pct",
        numerator_field="hallucination_score",
        unit="percentage",
        display_format="{value:.1f}%"
    ),
}

def compute_all_metrics(data: Dict[str, Any]) -> Dict[str, Any]:
    """Compute all canonical metrics from raw data"""
    results = {}
    for key, metric in CANONICAL_METRICS.items():
        results[key] = {
            "value": metric.compute(data),
            "display": metric.display_format.format(value=metric.compute(data)) if metric.compute(data) != metric.unavailable_value else metric.unavailable_value,
            "definition": metric.description,
            "unit": metric.unit
        }
    return results

def get_metric_definition(name: str) -> Optional[MetricDefinition]:
    """Get metric definition by name"""
    return CANONICAL_METRICS.get(name)


if __name__ == "__main__":
    # Test with sample data
    sample_data = {
        "sources_found": 25,
        "sources_extracted": 23,
        "valid_sources": 10,
        "rejected_sources": 15,
        "claims_extracted": 48,
        "claims_verified": 31,
        "evidence_nodes": 18,
        "evidence_edges": 40,
        "clusters": 8,
        "findings": 9,
        "confidence": 75.5,
        "diversity_numerator": 5,
        "diversity_denominator": 7,
        "claims_verified": 31,
        "total_claim_nodes": 31,
        "hallucination_score": 0.0,
    }
    
    metrics = compute_all_metrics(sample_data)
    for key, m in metrics.items():
        print(f"{key}: {m['display']} ({m['definition']})")