# Code-Repair Pipeline — Graph Diagram

> Render this file in VS Code's **Markdown Preview** (or any Mermaid-aware viewer) to see the diagram.
> For a standalone PNG/SVG run: `python visualize_graph.py`

```mermaid
flowchart TD
    START(["▶ START"]):::term
    END_(["⏹ END"]):::term

    arjun_init["arjun_init\ncoordinator – phase 1"]:::coord
    priya_diagnose["priya_diagnose\ndiagnose"]:::diag
    rohan_implement["rohan_implement\npatch"]:::impl
    sneha_test["sneha_test\ntest"]:::test
    vikram_review["vikram_review\nreview"]:::review
    arjun_route["arjun_route\ncoordinator – route"]:::coord
    sandbox_run["sandbox_run\nshared tool node"]:::sandbox

    %% ── Main forward flow ──────────────────────────────────────────────
    START          --> arjun_init
    arjun_init     --> priya_diagnose

    priya_diagnose  -->|"sandbox_request set"| sandbox_run
    priya_diagnose  -->|"no sandbox"| rohan_implement

    rohan_implement -->|"sandbox_request set"| sandbox_run
    rohan_implement -->|"no sandbox"| sneha_test

    sneha_test      -->|"sandbox_request set"| sandbox_run
    sneha_test      -->|"no sandbox"| vikram_review

    vikram_review   -->|"sandbox_request set"| sandbox_run
    vikram_review   -->|"no sandbox"| arjun_route

    %% ── sandbox_run routes back to caller (dashed) ─────────────────────
    sandbox_run -.->|"caller = priya"| priya_diagnose
    sandbox_run -.->|"caller = rohan"| rohan_implement
    sandbox_run -.->|"caller = sneha"| sneha_test
    sandbox_run -.->|"caller = vikram"| vikram_review

    %% ── arjun_route outcomes ────────────────────────────────────────────
    arjun_route -->|"fixed / escalated"| END_
    arjun_route -.->|"retry_same / retry_different"| rohan_implement
    arjun_route -.->|"rediagnose"| priya_diagnose

    %% ── Styles ──────────────────────────────────────────────────────────
    classDef term    fill:#6c7086,color:#cdd6f4,stroke:#9399b2
    classDef coord   fill:#89b4fa,color:#1e1e2e,stroke:#74c7ec
    classDef diag    fill:#a6e3a1,color:#1e1e2e,stroke:#94e2d5
    classDef impl    fill:#f38ba8,color:#1e1e2e,stroke:#eba0ac
    classDef test    fill:#fab387,color:#1e1e2e,stroke:#f9e2af
    classDef review  fill:#cba6f7,color:#1e1e2e,stroke:#b4befe
    classDef sandbox fill:#f9e2af,color:#1e1e2e,stroke:#fab387
```

## Legend

| Colour | Node | Role |
|--------|------|------|
| Blue   | `arjun_init` / `arjun_route` | Coordinator – entry point & routing decisions |
| Green  | `priya_diagnose` | Diagnoses the bug by running original code |
| Red    | `rohan_implement` | Writes & smoke-tests the patch |
| Peach  | `sneha_test` | Runs the patched code + optional edge cases |
| Mauve  | `vikram_review` | Independent verification before routing |
| Yellow | `sandbox_run` | Shared tool node – executes code for any agent |

**Solid arrows** = unconditional / primary flow
**Dashed arrows** = conditional back-edges (retries, rediagnosis, sandbox return)
