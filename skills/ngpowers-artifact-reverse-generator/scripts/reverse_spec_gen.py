#!/usr/bin/env python3
"""
reverse_spec_gen.py - Reverse engineering spec generator for brownfield codebases.
Scans source files (Go, Rust, Python, TS/JS) and generates baseline PSDD service specs with file:/// Ground Truth links.
"""

import os
import sys
import re
import json
import argparse
from pathlib import Path


def _bootstrap_ngpowers():
    for start in (
        os.environ.get("FRAMEWORK_ROOT", ""),
        os.path.realpath(__file__),
        os.path.abspath(__file__),
        os.getcwd(),
    ):
        if not start:
            continue
        curr = start if os.path.isdir(start) else os.path.dirname(start)
        while curr != os.path.dirname(curr):
            for sub in (
                "scripts",
                os.path.join(".ngpowers", "scripts"),
                os.path.join(".agents", "scripts"),
            ):
                cand = os.path.join(curr, sub)
                if os.path.isfile(os.path.join(cand, "load_config.py")):
                    if cand not in sys.path:
                        sys.path.insert(0, cand)
                    from load_config import bootstrap_framework_paths

                    return bootstrap_framework_paths()
            curr = os.path.dirname(curr)


_bootstrap_ngpowers()
from load_config import AGENT_ENV_DIRS, get_project_root


def scan_codebase_symbols(target_dir):
    symbols = {
        "routes": [],
        "classes_structs": [],
        "functions": [],
        "files_scanned": 0,
    }

    if not os.path.exists(target_dir):
        return symbols

    ignored_rev_dirs = {
        ".git", "node_modules", "__pycache__", "vendor", "target",
        "bin", "obj", ".vs", "TestResults", "packages",
    } | set(AGENT_ENV_DIRS)
    for root, dirs, files in os.walk(target_dir):
        dirs[:] = [
            d for d in dirs
            if d not in ignored_rev_dirs and not d.startswith("target-")
        ]
        for file in files:
            ext = os.path.splitext(file)[1].lower()
            if ext not in (".go", ".rs", ".cs", ".py", ".ts", ".js", ".sql"):
                continue

            full_path = os.path.join(root, file)
            try:
                rel_path = os.path.relpath(full_path, get_project_root()).replace("\\", "/")
            except ValueError:
                rel_path = os.path.relpath(full_path, target_dir).replace("\\", "/")
            symbols["files_scanned"] += 1

            try:
                with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()

                # Extract routes (Go/Express/FastAPI/Axum/ASP.NET Core Minimal & Attribute routing)
                route_matches = re.findall(
                    r'(?:GET|POST|PUT|DELETE|PATCH|app\.(?:get|post|put|delete|MapGet|MapPost|MapPut|MapDelete)|\.route|\[(?:Http(?:Get|Post|Put|Delete|Patch)|Route))\s*\(?\s*[\'"]([^\'"]+)[\'"]',
                    content,
                    re.IGNORECASE,
                )
                for r in route_matches:
                    symbols["routes"].append({"route": r, "file": rel_path})

                # Extract classes / structs / enums / traits / C# records & interfaces
                class_matches = re.findall(
                    r"(?:type\s+([A-Z]\w*)\s+struct|(?:class|record(?:\s+struct|\s+class)?|interface)\s+([A-Z]\w*)|pub\s+(?:struct|enum|trait)\s+([A-Z]\w*)|public\s+(?:readonly\s+)?(?:struct|enum)\s+([A-Z]\w*))",
                    content,
                )
                for m in class_matches:
                    name = m[0] or m[1] or m[2] or m[3]
                    if name:
                        symbols["classes_structs"].append({"name": name, "file": rel_path})

                # Extract top-level functions / public methods
                func_matches = re.findall(
                    r"(?:func\s+(?:\([^)]+\)\s+)?([A-Z]\w*)|def\s+([a-z]\w*)|function\s+([a-zA-Z]\w*)|pub\s+(?:async\s+)?fn\s+([a-zA-Z]\w*)|public\s+(?:(?:static|virtual|override|async|sealed)\s+)*[A-Za-z0-9_<>,.\[\]?]+\s+([A-Z]\w*)\s*\()",
                    content,
                )
                for m in func_matches:
                    name = m[0] or m[1] or m[2] or m[3] or m[4]
                    if name and not name.startswith("_"):
                        symbols["functions"].append({"name": name, "file": rel_path})

            except Exception as e:
                print(f"Warning scanning {full_path}: {e}", file=sys.stderr)

    return symbols


def generate_baseline_spec(target_dir, spec_type="service"):
    project_root = get_project_root()
    abs_target = os.path.abspath(target_dir) if os.path.isabs(target_dir) else os.path.join(project_root, target_dir)
    rel_target = os.path.relpath(abs_target, project_root).replace("\\", "/")

    symbols = scan_codebase_symbols(abs_target)

    service_slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", os.path.basename(abs_target.rstrip("/\\")) or "service").strip("-").lower() or "service"
    doc_type = "service_spec" if spec_type == "service" else "frontend_spec"

    lines = [
        "---",
        f"id: {service_slug}",
        f"type: {doc_type}",
        f"service: {service_slug}",
        "version: 1.0.0",
        "owner: team-lead",
        "status: active",
        "---",
        "",
        f"# Живая Спецификация Сервиса: [{rel_target}]",
    ]
    lines.append("")
    lines.append("> [!NOTE]")
    lines.append(
        f"> Данная спецификация была автоматически сгенерирована Reverse Spec Generator на основе кода в `{rel_target}`."
    )
    lines.append("> Все описания опираются на поинтерные ссылки (Ground Truth). Не дублируйте сырой код сюда.")
    lines.append("")
    def _spec_link(rel_to_proj: str) -> str:
        full_file = os.path.join(project_root, rel_to_proj.replace("/", os.sep))
        if not os.path.exists(full_file):
            full_file = os.path.join(abs_target, rel_to_proj.replace("/", os.sep))
        try:
            rel_spec = os.path.relpath(full_file, abs_target).replace("\\", "/")
            return rel_spec or "."
        except ValueError:
            return Path(os.path.abspath(full_file)).as_uri()

    lines.append("## 1. Обзор модуля")
    lines.append(f"* **Сканируемый каталог:** [`{rel_target}`](.)")
    lines.append(f"* **Обработано файлов:** {symbols['files_scanned']}")
    lines.append("")

    lines.append("## 2. Обнаруженные эндпоинты / Маршруты API")
    if symbols["routes"]:
        for r in symbols["routes"]:
            lines.append(f"* `ROUTE` `{r['route']}` -> defined in [`{r['file']}`]({_spec_link(r['file'])})")
    else:
        lines.append("* Явных API-маршрутов в сканируемом каталоге не обнаружено.")
    lines.append("")

    lines.append("## 3. Ключевые структуры данных и классы")
    if symbols["classes_structs"]:
        for c in symbols["classes_structs"]:
            lines.append(f"* `struct/class` `{c['name']}` -> [`{c['file']}`]({_spec_link(c['file'])})")
    else:
        lines.append("* Публичных структур или классов не обнаружено.")
    lines.append("")

    lines.append("## 4. Публичные функции и сервисные методы")
    if symbols["functions"]:
        for fn_item in symbols["functions"][:25]:
            lines.append(f"* `fn` `{fn_item['name']}` -> [`{fn_item['file']}`]({_spec_link(fn_item['file'])})")
        if len(symbols["functions"]) > 25:
            lines.append(f"* ... и еще {len(symbols['functions']) - 25} функций.")
    else:
        lines.append("* Публичных функций не обнаружено.")
    lines.append("")

    lines.append("## 5. Правила актуализации спецификации")
    lines.append("> [!IMPORTANT]")
    lines.append("> Спецификация отражает только актуальное состояние системы (Current State Only). Новые модули добавляйте, изменённые — перезаписывайте на месте, удалённые — удаляйте. Историю изменений внутри спеки вести НЕ нужно (историю хранит Git).")
    lines.append("")
    lines.append("## 🧪 6. Сценарии поведения системы (Living BDD Baseline)")
    lines.append("")
    lines.append("> Добавьте верифицированные BDD-сценарии `### [SCN-*]` через Delta Specs (`.delta.md`) по мере развития сервиса.")
    lines.append("")

    output_filename = "service_spec.md" if spec_type == "service" else "frontend_spec.md"
    output_path = os.path.join(abs_target, output_filename)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    return {
        "status": "success",
        "output_path": output_path,
        "files_scanned": symbols["files_scanned"],
        "routes_count": len(symbols["routes"]),
        "structs_count": len(symbols["classes_structs"]),
        "functions_count": len(symbols["functions"]),
    }


def main():
    parser = argparse.ArgumentParser(description="Reverse engineering spec generator for brownfield codebases.")
    parser.add_argument("--dir", required=True, help="Target directory to scan")
    parser.add_argument("--type", choices=["service", "frontend"], default="service", help="Specification type")
    parser.add_argument("--json", action="store_true", help="Output result as JSON")
    args = parser.parse_args()

    res = generate_baseline_spec(args.dir, args.type)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] Baseline spec generated at: {res['output_path']} ({res['files_scanned']} files scanned)")


if __name__ == "__main__":
    main()
