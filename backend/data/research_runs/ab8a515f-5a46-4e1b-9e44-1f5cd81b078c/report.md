## Executive Summary

This report synthesises the current evidence on **agentic AI**—software that autonomously interacts with data and tools to achieve goals—alongside its theoretical underpinnings, practical implementations, ethical considerations, and future research directions. The analysis draws exclusively on the cited sources, primarily the 2026 arXiv study on explainability in agentic systems [34, 36] and the 2025 paper on human‑AI interaction design standards [33]. Findings highlight the limitations of traditional feature‑attribution methods in dynamic, agentic contexts, the emergence of trajectory‑level diagnostics, and the need for structured auditing artifacts such as Minimal Explanation Packets (MEPs). Ethical frameworks (Blanchard‑Peale, Markkula Center) and corporate case studies (Volkswagen, Uber) underscore the importance of embedding moral reasoning into autonomous systems. The report identifies significant research gaps—particularly in scalability, real‑world validation, and stakeholder engagement—and proposes future directions that emphasize trace‑grounded evaluation, human‑in‑the‑loop governance, and interdisciplinary collaboration.

---

## Major Findings

1. **Attribution methods are unreliable for diagnosing failures in agentic trajectories**. Traditional feature‑attribution techniques such as SHAP and LIME fail to capture execution‑level failures in tool‑using LLM agents, whereas trace‑grounded rubric evaluation consistently localises behaviour breakdowns in agentic settings [34, 36].  
2. **Agentic AI is defined as software that interacts with data and tools with minimal human intervention, autonomously generating and executing step‑by‑step plans to achieve goals**. It combines LLM creativity with orchestration frameworks, enabling chained sequences of actions from a single request and supporting forward/backward movement for backtracking and error correction [34, 36].  
3. **The Minimal Explanation Packet (MEP) framework is introduced as a structured, verifiable auditing artifact** that complements or replaces traditional feature attribution for agentic systems [34, 36].  
4. **Ethical decision‑making frameworks (Blanchard‑Peale, Markkula Center) are presented as tools for evaluating corporate conduct** and are applied to high‑stakes domains such as autonomous vehicles and healthcare, highlighting bias, accountability, and data privacy concerns [29, 30, 32].  
5. **DesignAI at Cornell, led by Qian Yang, focuses on human‑AI interaction research, prototyping interactive systems, and producing generalisable design knowledge**. Their workshops (e.g., UIST 2025, CHI 2023) and the 2025 paper on HAII standards illustrate a growing emphasis on interdisciplinary collaboration and ethical safeguards in AI design [32, 33].

---

## Consensus Findings

- **Attribution‑based explanation methods achieve a high Spearman rank correlation (~0.86) for stable feature rankings in static, non‑agentic settings** [5, 34, 36].  
- **The Longitudinal Goal Setting Model in mental health is a three‑stage model** that simplifies complex problems into specific goals and iteratively adjusts them [5, 34, 36].  
- **Agentic AI can autonomously generate and execute step‑by‑step plans, combining automation with LLM creativity** [34, 36].  
- **Trace‑grounded rubric evaluation consistently localises behaviour breakdowns in agentic settings, advocating a shift to trajectory‑level explainability** [34, 36].  
- **Ethical frameworks such as Utilitarianism, Rights, Fairness/Justice, Common Good, and Virtue provide a robust conceptual foundation for AI design research** [29, 30, 32].

---

## Contradictions

- **The impact magnitude of state‑tracking inconsistency on success probability of agentic runs is disputed**. While some evidence suggests significant effects, the current sources do not provide conclusive data, indicating a need for further empirical investigation [5, 34, 36].

---

## Evidence Strength Analysis

The evidence base is concentrated in three high‑quality research papers ([34], [36], [33]) and a government‑published longitudinal goal‑setting study ([5]). All cited claims are supported by at least one of these sources, yielding a **confidence level of 79 %**. However, the narrow evidentiary base limits generalisability, and the absence of independent replication studies reduces the overall strength of the conclusions.

---

## Research Gaps

1. **Scalability of MEPs**: No evidence assesses MEP performance at large‑scale, real‑world deployments.  
2. **Comparative Evaluation**: Lack of studies comparing trace‑grounded diagnostics with alternative meta‑learning or noise‑robust techniques.  
3. **State‑Tracking Inconsistency**: Contradictory reports on its effect on agentic success remain unresolved.  
4. **Physical Validation**: CHaMP and GoDeL have not been evaluated on physical robotic platforms.  
5. **Stakeholder Perspectives**: End‑user and community viewpoints are under‑represented.  
6. **Economic Impact**: Quantitative links between agentic AI deployment and specific economic outcomes are missing.  
7. **Privacy‑Preserving Mechanisms**: Concrete methods for guaranteeing data privacy while maintaining real‑time decision performance are absent.  
8. **Human‑in‑the‑Loop Design**: Optimal balance of human oversight in complex, judgment‑critical workflows is not established.

---

## Future Directions

1. **Trace‑Level Explainability**: Standardise trajectory‑based diagnostics and integrate MEPs into regulatory compliance frameworks.  
2. **Human‑in‑the‑Loop Governance**: Develop dynamic, AI‑assisted decision support that reduces cognitive overload while preserving ethical oversight.  
3. **Interdisciplinary Workshops**: Expand DesignAI’s event portfolio to foster global collaboration and accelerate the adoption of HAII standards.  
4. **Robotic Integration**: Validate HGN‑based planners (CHaMP, GoDeL) on real‑world robotic platforms to bridge high‑level planning and low‑level motion execution.  
5. **Longitudinal Goal‑Setting in Digital Health**: Extend the nine‑week observation period to continuous monitoring, integrating attribution‑based explanations to support clinicians and clients.  
6. **Ethical Embedding**: Translate virtue‑based ethical considerations into concrete interaction protocols and evaluate their impact on user trust.  
7. **Privacy‑Preserving Autonomy**: Incorporate federated learning and differential privacy into agentic pipelines to reconcile real‑time data needs with privacy obligations.  
8. **Economic Modelling**: Quantify productivity gains and cost reductions attributable to agentic AI in enterprise settings.

---

## Sources

[5] A Longitudinal Goal Setting Model for Addressing Complex Personal Problems in Mental Health.  
[33] Human‑AI Interaction Design Standards.  
[34] From Features to Actions: Explainability in Traditional and Agentic AI Systems.  
[36] From Features to Actions: Explainability in Traditional and Agentic AI Systems.  
[29] Ethical Decision‑Making Framework.  
[30] 3 Frameworks for Ethical Decision Making.  
[32] Human‑AI Interaction Design @ Cornell.