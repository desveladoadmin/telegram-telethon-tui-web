# ZPL App — UI Design Folder

This folder mirrors front-end files using **symlinks** so that `ui/templates/`
and `ui/static/` always point to the live production directories.

**There is no separate copy to maintain.** Editing files in `ui/templates/`
edits the same files served by the live app.

## Folder Structure

```
ui/
├── README.md           ← this file
├── templates/ -> ../templates/   (symlink — always in sync)
└── static/   -> ../static/       (symlink — always in sync)
```

## Design System Overview

All inline CSS uses namespaced CSS custom properties:

| Namespace | Used in          | Purpose                        |
|-----------|------------------|-------------------------------|
| `--sa-*`  | master.html      | System Admin control room      |
| `--blg-*` | scan.html        | Bloomberg-style scan page      |
| `--zc-*`  | zerodha_connect  | Zerodha / trading dashboard    |

## How Templates Work

Templates use **Jinja2** (Flask templating):
- `{% extends "layout.html" %}` — inherits base nav + Bootstrap
- `{% block content %}...{% endblock %}` — page-specific content
- `{{ variable }}` — server-injected data
- `{% for x in list %}...{% endfor %}` — loops (keep intact)
- `{% if condition %}...{% endif %}` — conditionals (keep intact)

**When designing**: only edit the `<style>` blocks and HTML structure.
Do NOT change `{{ }}` or `{% %}` template expressions.

## Deployment

Since `ui/templates/` is a symlink to `templates/`, changes take effect
immediately after `systemctl restart zplapp.service`. No copy step needed.
