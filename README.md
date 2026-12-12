# MinhaVez

> **Rastreador da fila de nomeação de concursos públicos com extração estruturada por IA.**

O **MinhaVez** lê os Diários Oficiais diariamente (começando pelo **DOU / INLABS**), extrai de forma estruturada os atos de **nomeação, convocação, retificação e tornar sem efeito** usando modelos de linguagem com *structured outputs*, resolve a posição atual da fila por concurso/cargo e notifica quem está aguardando convocação quando a sua vez se aproxima.

> **Status:** Em construção (M0/M1 — especificação arquitetural, pipeline de extração e Golden Set de Evals).

---

## Por que este projeto existe

Quem é aprovado em concurso público — especialmente em cadastro reserva — passa meses ou anos acompanhando PDFs extensos do Diário Oficial. Buscas genéricas por palavra-chave não resolvem retificações nem respondem à pergunta central: **"até qual classificação esse concurso já convocou?"**.

O MinhaVez transforma textos oficiais não estruturados em uma **fila auditável por concurso, cargo, localidade e tipo de vaga**, combinando engenharia de dados, IA em produção com controle explícito de incerteza e SEO programático.

---

## Arquitetura Planejada

```mermaid
flowchart LR
    DOU["DOU / INLABS\n(e Querido Diário)"] -->|Coleta diária| SEG["Segmentador\n(Regras & Regex)"]
    SEG -->|Triagem barata| EXT["Extrator LLM\n(Structured Outputs + Pydantic)"]
    EXT -->|Score de confiança| VAL["Validador & Regras\n(Classificação / Cargo / Hash)"]
    VAL -->|Alta confiança| DB[(PostgreSQL + JSONB)]
    VAL -->|Baixa confiança| REV["Fila de Revisão Humana"]
    REV --> DB
    DB --> API["FastAPI + SQLAlchemy 2"]
    DB --> NOTIF["Alertas (E-mail / Telegram)"]
    API --> WEB["Next.js App Router (SSR / ISR)"]
    EVALS["evals/ Golden Set\n(CI Regression Gate)"] -.->|pytest + Langfuse| EXT
```

---

## Decisões de Engenharia & IA em Produção

- **Monólito Python no Backend (`ADR-001`):** Pipeline de coleta/IA, workers e API REST no mesmo repositório (`Python 3.12+`, `FastAPI`, `Pydantic`, `SQLAlchemy 2`, `Celery + Redis`), compartilhando modelos de dados e banco PostgreSQL.
- **Extração Estruturada + Controle de Incerteza:** Toda extração segue JSON Schema estrito com *score* de confiança. Extrações ambíguas ou abaixo do limiar vão automaticamente para uma fila de revisão humana antes de disparar alertas.
- **Golden Set & Gate de Evals no CI (`evals/`):** Conjunto anotado de atos reais medindo precisão por campo; regressões na extração bloqueiam o merge no GitHub Actions.
- **Observabilidade & Controle de Custo:** Tracing por ato no **Langfuse** (prompt, versão do modelo, latência, custo e resultado) + triagem prévia por regras determinísticas e cache por hash do documento.
- **LGPD por Design:** Páginas públicas indexáveis exibem apenas posições agregadas da fila (sem nomes indexáveis); vínculos individuais do usuário permanecem privados e com exclusão completa sob demanda.

---

## Stack

| Camada | Tecnologias |
| :--- | :--- |
| **Coleta, IA & Evals** | Python 3.12+, Pydantic, httpx, pytest, Structured Outputs, Langfuse |
| **API & Orquestração** | FastAPI, SQLAlchemy 2, Alembic, Celery + Celery Beat + Redis |
| **Frontend & SEO** | Next.js (App Router, SSR/ISR), TypeScript, Tailwind CSS |
| **Banco de Dados** | PostgreSQL (relacional + JSONB para auditoria de extrações) |
| **Observabilidade & Alertas** | Langfuse, Sentry, Resend (e-mail transacional), Telegram Bot |
| **CI/CD & Infra** | GitHub Actions (`pytest`, `Ruff`, `mypy`, `evals`), Docker, Vercel |

---

## Roadmap

- [ ] **M0 · Validação da Fonte:** Coletor diário do DOU (INLABS) separando atos de pessoal.
- [ ] **M1 · Golden Set v0:** 100 atos anotados manualmente + baseline medido no `README.md`.
- [ ] **M2 · Pipeline Diário:** Coleta, triagem, extração, validação e persistência rodando autonomamente.
- [ ] **M3 · Produto MVP:** Páginas públicas SSR/ISR no Next.js, inscrição de usuários e alertas por e-mail.
- [ ] **M4 · Qualidade & Observabilidade:** Gate de evals no CI, painel de revisão humana, Langfuse e monitoramento de custo.
- [ ] **M5 · Comunidade:** Bot no Telegram para grupos de aprovados.
- [ ] **M6 · Expansão:** Diários Estaduais e Municipais via API do Querido Diário.
