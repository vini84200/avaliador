# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A Django platform for submitting system outputs (LLM responses, search results,
translations, summaries, extractions — anything comparable) to blind human expert
judgment, with bias controls built into the data model and ordinal-appropriate
statistics. Domain-agnostic: an item's content is free-form JSON, and the study
declares how to render it. All code, comments, and UI text are in Portuguese
(pt-br) — match that when writing code or communicating within the repo. Commit
messages are Portuguese too, but wrapped in Conventional Commits, whose type and
scope stay in English (see **Commits and releases**).

Read `MANUAL.md` for the full methodology and interface walkthrough (roles, study
creation, gold items, queue draws, analysis, unlocking) — it's the source of
truth for how the platform is supposed to behave and why. `README.md` is the
short version.

## Commands

```bash
mise run instalar   # uv sync — install deps locally, outside Docker
mise run subir       # docker compose up --build -d — http://localhost:8001
mise run parar       # docker compose down
mise run migrar      # docker compose exec web python manage.py migrate
mise run shell       # docker compose exec web python manage.py shell
mise run testes      # uv run python manage.py test avaliacoes -v 2 — SQLite, no Docker
```

```bash
mise run lancar          # npx release-it — versiona, gera changelog, tag e release
mise run lancar-ensaio   # npx release-it --dry-run — ensaia sem alterar nada
```

Documentation lives in `docs/`: `METODOLOGIA.md` (the methodological guide,
with rehype-citation `[@key]` citations backed by `docs/referencias.bib`) and
`RECOMENDACOES.md` (outstanding gaps, with applied items marked).

Run a single test class or case directly with uv (no Docker/Postgres needed —
settings fall back to SQLite when `POSTGRES_DB` isn't set):

```bash
uv run python manage.py test avaliacoes.tests.TestesAmostragem
uv run python manage.py test avaliacoes.tests.TestesAmostragem.test_fila_e_balanceada_entre_populacoes
```

Test the core with the optional domain integration disabled (it must still pass
fully, since `avaliacoes` cannot depend on `integracao_ontologia`):

```bash
INTEGRACAO_ONTOLOGIA=0 uv run python manage.py test avaliacoes -v 2
```

Management commands (all under `docker compose exec web python manage.py …` in
Docker, or `uv run python manage.py …` locally):

| Command | Purpose |
|---|---|
| `criar_pesquisa <config.json>` | Create a study (design, script, populations) from JSON |
| `importar_itens <slug> --populacao N --arquivo F` | Load items (JSON/CSV) for one population |
| `criar_avaliadores <slug> nome...` | Create evaluator accounts + participations |
| `criar_pesquisador <nome>` | Create a researcher account (management access, not superuser) |
| `sortear_filas <slug> [--substituir]` | Draw balanced queues |
| `analisar_pesquisa <slug>` | Run the analysis in the terminal |
| `importar_extracao` / `criar_treino` | `integracao_ontologia` only |

## Commits and releases

### Conventional Commits

**Commit self-contained changes as you go, using
[Conventional Commits](https://www.conventionalcommits.org/).** A self-contained
change is one that leaves the suite green and the app working on its own — a
bug fix, one feature, one refactor, a docs update. Prefer several small such
commits over one large mixed one; do not bundle an unrelated drive-by fix into a
feature commit.

Format — **type and scope in English** (they are parsed by tooling), **subject
in Portuguese** like the rest of the repo:

```
feat(analise): grafico de barras divergentes por pergunta ordinal

Distribuicoes com a mesma mediana podem esconder discordancias bem
diferentes; o grafico torna isso visivel.
```

Types in use here: `feat`, `fix`, `refactor`, `perf`, `docs`, `test`, `build`,
`ci`, `chore`. Useful scopes mirror the module names: `analise`, `estatistica`,
`amostragem`, `admin`, `assistente`, `exportacao`, `graficos`, `docs`.

Two rules that matter because they drive the version bump:

- **`feat:`** bumps the minor, **`fix:`** bumps the patch. Everything else
  (`docs`, `chore`, `refactor`, `test`…) bumps nothing on its own.
- A **breaking change** takes `!` after the type/scope **and** a
  `BREAKING CHANGE:` footer explaining the migration. In this project that
  means anything that invalidates data already collected or changes what a
  stored study means — a new required field on `Pesquisa`, a change to how
  `analise` filters responses, a migration that is not backward compatible.

Still commit or push only when asked; the convention governs *how* to write the
commit, not *when* to make one.

The whole history follows this convention — the five pre-existing commits were
reworded retroactively — so `release-it` derives the next version on its own
with no explicit argument.

### Releasing with release-it

`release-it` (config in `.release-it.json`) is the only reason Node exists in
this repo — the application has no JavaScript. It reads and writes the version
in **`pyproject.toml`** (`project.version`, via `@release-it/bumper`), builds
`CHANGELOG.md` from the conventional commits
(`@release-it/conventional-changelog`, `conventionalcommits` preset), commits,
tags `vX.Y.Z`, pushes, and opens a GitHub release.

```bash
mise run lancar-ensaio     # always do this first
mise run lancar            # the real thing
npx release-it minor       # override the bump the commits imply
npx release-it 1.0.0       # or pin an explicit version
```

What the config already enforces, so you do not have to check by hand:

- `hooks.before:init` runs the full test suite — **a release cannot happen with
  a failing suite**;
- `git.requireBranch: "main"` and `requireCleanWorkingDir: true`;
- the release commit itself is `chore(release): v${version}`.

The npm plugin is disabled (`"npm": false`): nothing is ever published to the
npm registry, and there is no `package.json` version to keep in sync — the
version of record is `pyproject.toml`.

A **`GITHUB_TOKEN`** env var is needed to create the GitHub release
automatically; without it release-it falls back to opening a pre-filled release
form in the browser, which is fine for occasional manual releases.

`package.json` and `node_modules` are excluded from the Docker image via
`.dockerignore` — release tooling must never reach production. `package-lock.json`
**is** committed, so the tool version is reproducible.

## Architecture

Two Django apps with a strict one-way dependency:

```
avaliacoes/              core — generic, required, knows no domain
integracao_ontologia/    optional domain integration (ontology instance extraction)
```

`avaliacoes` never imports anything domain-specific. `integracao_ontologia` is
toggled purely by the `INTEGRACAO_ONTOLOGIA` env var (`plataforma/settings.py`);
turning it off must leave the full core test suite passing. To support a new
domain, write a management command that builds a JSON dict per item and calls
`avaliacoes.servicos.importar_registros` (or emits a file and uses the generic
`importar_itens` command) — nothing in the core should need to change for that.

### `avaliacoes/` module responsibilities

| File | Responsibility |
|---|---|
| `models.py` | Data model and the bias controls (blinding, queue types, exclusion) |
| `amostragem.py` | Queue drawing — balancing, overlap, retest, gold items, no-equivalents rule |
| `estatistica.py` | Statistical tests, effect sizes, inter-rater agreement |
| `analise.py` | Assembles the analysis report from the raw statistics |
| `assistente.py` | Guided multi-step study-creation wizard (draft state machine) |
| `views.py` | Evaluator-facing screens and the analysis view |
| `admin.py` | Researcher-facing management area (Django admin, heavily customized) |
| `servicos.py` | Study/item creation and import rules, shared by CLI commands and the admin UI — this is the single source of truth both paths must agree with |
| `leitura.py` | Parsing of uploaded JSON/CSV/Parquet into item records |
| `forms.py` | Management forms |
| `exportacao.py` | Long-format CSV export + generated R analysis script |
| `graficos.py` | Server-side SVG diverging bar charts for the analysis |
| `auditoria.py` | Hash-chained audit log, seed commit-reveal, 12 protocol rules, external anchoring |
| `tests.py` | Protocol guarantees — see class names below |

### Core domain concepts (see MANUAL.md §1 for full detail)

`Pesquisa` (study) → `População` (one compared system/model, given an opaque
sampled code A/B/C, never shown) → `Item` (free-JSON judged unit) → `Pergunta`
(scale/binary/categorical/number/text question) / `Rótulo` (multi-select
problem tag with severity) → `Participação` (evaluator↔study link) →
`Atribuição` (one item in an evaluator's queue, at a sampled position) →
`Resposta` (the judgment).

Three assignment types share one queue, indistinguishable to the evaluator:
**normal** (enters analysis), **item-ouro**/gold (known answer key, measures
attention/competence, excluded from population analysis), **reteste**/retest
(a repeat of an earlier item for the same evaluator, measures internal
consistency, also excluded from analysis).

### Design invariants worth knowing before touching this code

These are enforced by tests in `tests.py` (see `TestesCegamento`,
`TestesGarantiasDoProtocolo`, `TestesAmostragem`) — treat them as constraints,
not implementation details to refactor away:

- **Double-blind, two levels.** The evaluator screen never reveals which
  population an item came from. The analysis view shows opaque population
  codes until "unlock", which is refused unless blind-phase written conclusions
  have been recorded first (irreversible once done).
- **No equivalents in one queue.** An item's `chave_equivalencia` identifies
  "the same real-world object" across populations; the sampler guarantees no
  evaluator ever judges two versions of the same object (would anchor the
  second judgment on the first).
- **Missing fields are silently omitted**, never shown as "None" — showing
  absence would itself leak which population an item belongs to.
- **`servicos.py` is the only place that implements creation/import rules.**
  Both the CLI (`criar_pesquisa`, `importar_itens`) and the admin UI /
  wizard call into it, specifically so the two paths cannot diverge.
- **Yield (`rendimento estimado`) is hidden during the blind phase** because it
  exposes population size, which can identify which system is which.
- **Exclusion criteria must be fixed before data collection** and are recorded
  with a reason; the "no exclusions" analysis is always computed and shown
  alongside the primary one. This applies to both `Participacao.excluida` and
  `Item.excluido`.
- **The protocol locks when collection opens.** `abrir_coleta` snapshots the
  script and sampling parameters into `Pesquisa.protocolo_versoes` and makes
  them read-only in the admin (`servicos.protocolo_travado`, enforced via
  `PesquisaAdmin.get_readonly_fields` and the inline permission methods).
  Changing them requires an explicit written justification
  (`destravar_protocolo` / `retravar_protocolo`), which appends a new version
  without discarding earlier ones.
- **Consent gates the queue.** If `Pesquisa.termo_consentimento` is set,
  `avaliar` redirects to `instrucoes` until `Participacao.consentimento_em` is
  recorded.
- **A pesquisador sees only their own studies.** `Pesquisa.dono` (nullable)
  restricts every admin surface — changelists, the seven `PesquisaAdmin`/
  `PopulacaoAdmin`/`ItemAdmin` custom views, the wizard steps — to the owner
  (`servicos.pode_gerenciar`), except superusers (see everything) and orphan
  studies with `dono=None` (visible to any pesquisador, so pre-existing
  studies don't silently disappear behind a control that didn't exist when
  they were created). None of these ~15 surfaces share a common gate — each
  was patched individually (`RestritoAoDonoAdminMixin` for `ModelAdmin`
  querysets, explicit checks for the raw `get_object_or_404` bypasses) — so a
  new admin surface on `Pesquisa` or anything hanging off it needs the same
  treatment, not an assumption that `get_queryset` alone covers it.
  `Visualizador` grants read-only access (analysis, audit trail, exports —
  never unlock, never management) to one study for a user who need not be
  staff or a pesquisador at all; `servicos.pode_visualizar` is the single
  predicate both `views.py` and the admin check.
- **No statistics are implemented in this project.** Everything is delegated to
  scipy (rank tests, bootstrap, distributions), statsmodels (Holm correction)
  and the `krippendorff` package (agreement). They are hard runtime
  dependencies, not optional. `estatistica.py` is an *adapter* layer: it
  converts domain structures to what each library expects, guards the edge
  cases where they raise or return `nan`, and exposes a stable contract to
  `analise.py`. **Do not reintroduce hand-rolled statistical routines** — this
  was migrated deliberately, reversing an earlier decision.
- **The residual risk is calling a library wrong**, not bad math, so
  `TestesAdaptadoresEstatisticos` checks each adapter against a *direct
  definition* (brute-force pair counting for Cliff's delta, exact permutation
  for Mann-Whitney, the coincidence matrix for Krippendorff's alpha, the
  sequential definition for Holm). Keep that shape when adding adapters.
- **The audit chain is tamper-*evident*, not tamper-proof.** `auditoria.py`
  chains events by hash per study, but it lives in the same DB as the data —
  anyone with write access can rewrite an event and recompute the chain. What
  makes it proof is the external anchor (OpenTimestamps). Say so in any
  user-facing text; the LLM report already does. Never claim more.
- **Anchoring never appends an event to the chain it anchors.** `ancorar()`
  only writes an `AncoraAuditoria` row (with its own `ator`, blank when the
  automatic service triggered it). If it also registered a chain event, the tip
  would move to that unanchored event, so the next automatic run would anchor
  *that*, appending another event, forever — a dormant study would accumulate
  one anchoring event per interval indefinitely. Never add a `registrar(...)`
  call inside `ancorar()`.
- **Anchoring is automatic, and it must never block a request.** The `ancoragem`
  compose service runs `manage.py ancoragem_automatica` in a loop (default
  every 1800s, `AUDITORIA_INTERVALO_ANCORAGEM`), anchoring every study with
  unanchored chain events and promoting pending anchors. `auditoria.ancorar()`
  never raises — network/calendar failures are caught and recorded as a
  `FALHOU` anchor, never bubbled up. Do not call `auditoria.ancorar()` from a
  request/response path (views, admin actions); it is a network round-trip and
  belongs only in the background command. `mise run ancorar <slug>` remains for
  forcing an immediate anchor on demand.
- **Every audit event records the code version that produced it**
  (`EventoAuditoria.versao_codigo`, from `pyproject.toml` plus `git describe`
  when the repo is present, including `-dirty`). It is **inside the hash**, so
  rewriting which version produced a record breaks the chain. Any change to
  `calcular_hash`'s inputs invalidates every event already recorded — if you
  change it, say so and update section 5 of the LLM report, which teaches the
  canonical algorithm, or it will teach a verification that fails.
- **The seed seal is UI-level.** The platform stores `Pesquisa.semente` at all
  times (it needs it to draw). The cryptographic guarantee is *immutability*
  (the commitment `H(semente‖sal)` is in the chain from draw time), not secrecy.
  Do not reintroduce the seed into `CAMPOS_DO_PROTOCOLO`, admin forms, success
  messages or command stdout — it leaked in five places and each was closed.
- **The draw must stay determined by the seed alone.** `amostragem.py` orders
  its querysets by `id` explicitly; that ordering is part of the proof, not
  style. Without it an auditor cannot recompute queues from the revealed seed.
- **Guard `nan` at every library boundary.** `scipy.stats.kruskal` and
  `mannwhitneyu` return `nan` (not an exception) when all values are identical
  — a real case here, e.g. every evaluator giving the same score. Propagating
  `nan` breaks the Holm correction and the templates.

## Configuration

Settings (`plataforma/settings.py`) read entirely from environment variables,
documented in `exemplo.env`. Postgres is used when `POSTGRES_DB` is set
(Docker); otherwise it falls back to local SQLite (`dados.sqlite3`), which is
what `mise run testes` and direct `manage.py test` runs use. `INTEGRACAO_ONTOLOGIA`
(default `1`) toggles the optional app.
