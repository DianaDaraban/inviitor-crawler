# Contributing

Thank you for your interest in contributing!

## Development Setup

```bash
pip install -e ".[dev]"
pytest -q
```

## Reporting Issues

Open a [GitHub Issue](https://github.com/{{GITHUB_OWNER}}/{{GITHUB_REPO}}/issues) with:
- Clear description of the problem
- Steps to reproduce
- Expected vs actual behavior

## Job Sources

A derived scraper extracts jobs from the company's own careers listing
(`{{CAREER_URL}}`) and its job sitemap (`{{SITEMAP_URL}}`).

If the careers page changes its DOM structure, update the **selector cascades**
in `config/scraper.json` (primary + fallbacks) — the self-healing cascade in
`scraper/self_healing.py` and the tests in `tests/` mean one broken selector
should not fail a run. Add a test per new fallback level.

## License

By contributing, you agree that your contributions will be licensed under the MIT License.

## Filtre si extragere

Citește [`QA_RULES.md`](QA_RULES.md) înainte să schimbi filtre, recipe-uri, extragere sau upload. Fiecare regulă are un test de regresie; o schimbare de filtru fără test nu se acceptă.
