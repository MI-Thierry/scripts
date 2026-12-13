#!/usr/bin/env python3
"""Export one endpoint from an OpenAPI (3.x) or Swagger (2.0) document.

The result is a smaller, valid spec that holds only the chosen path/method(s)
and every component it references, directly or through other components.

Usage:
    python export_endpoint.py openapi.json /airtime/prepare
    python export_endpoint.py openapi.yaml /airtime/prepare -m post -o prepare.yaml
    python export_endpoint.py openapi.json /airtime/prepare -o prepare.md   # Markdown docs
    python export_endpoint.py openapi.json /airtime/prepare -f markdown -c   # Markdown to clipboard
"""

import argparse
import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path

HTTP_METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}


def load_spec(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in {".yaml", ".yml"}:
        return _yaml().safe_load(text)
    return json.loads(text)


FORMAT_BY_SUFFIX = {".json": "json", ".yaml": "yaml", ".yml": "yaml", ".md": "markdown", ".markdown": "markdown"}


def render(spec: dict, fmt: str) -> str:
    if fmt == "yaml":
        return _yaml().safe_dump(spec, sort_keys=False, allow_unicode=True)
    if fmt == "markdown":
        return to_markdown(spec)
    return json.dumps(spec, indent=2, ensure_ascii=False) + "\n"


def print_text(text: str) -> None:
    # The Windows console defaults to a legacy code page that can't encode every character.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdout.write(text)


def copy_to_clipboard(text: str) -> None:
    if sys.platform == "win32":
        # clip.exe reads stdin in the ANSI code page unless it gets UTF-16 with a BOM.
        commands = [(["clip"], "utf-16")]
    elif sys.platform == "darwin":
        commands = [(["pbcopy"], "utf-8")]
    else:
        commands = [(["wl-copy"], "utf-8"),
                    (["xclip", "-selection", "clipboard"], "utf-8"),
                    (["xsel", "--clipboard", "--input"], "utf-8")]
    for command, encoding in commands:
        if shutil.which(command[0]) is None:
            continue
        subprocess.run(command, input=text.encode(encoding), check=True)
        return
    sys.exit("No clipboard tool found. On Linux, install wl-clipboard, xclip or xsel.")


def _yaml():
    try:
        import yaml
    except ImportError:
        sys.exit("YAML needs PyYAML: pip install pyyaml")
    return yaml


def resolve_pointer(spec: dict, ref: str):
    # Only local refs ("#/...") can be copied; external files are left as they are.
    node = spec
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        node = node[part]
    return node


def collect_refs(node, spec: dict, found: set[str]) -> None:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/") and ref not in found:
            found.add(ref)
            collect_refs(resolve_pointer(spec, ref), spec, found)
        for value in node.values():
            collect_refs(value, spec, found)
    elif isinstance(node, list):
        for item in node:
            collect_refs(item, spec, found)


def set_pointer(target: dict, ref: str, value) -> None:
    parts = [p.replace("~1", "/").replace("~0", "~") for p in ref[2:].split("/")]
    node = target
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = copy.deepcopy(value)


def used_security_schemes(spec: dict, operations: list[dict]) -> set[str]:
    names = set()
    for requirement in spec.get("security", []):
        names.update(requirement)
    for op in operations:
        for requirement in op.get("security", []):
            names.update(requirement)
    return names


def export_endpoint(spec: dict, path: str, methods: list[str] | None) -> dict:
    paths = spec.get("paths", {})
    if path not in paths:
        close = [p for p in paths if path.strip("/") in p]
        hint = f" Did you mean: {', '.join(close[:5])}" if close else ""
        sys.exit(f"Path not found: {path}.{hint}")

    path_item = paths[path]
    available = [m for m in path_item if m in HTTP_METHODS]
    wanted = [m.lower() for m in methods] if methods else available
    missing = [m for m in wanted if m not in available]
    if missing:
        sys.exit(f"Method(s) {', '.join(missing)} not on {path}. Available: {', '.join(available)}")

    # Path-level keys (parameters, servers, summary...) apply to every method, so keep them.
    new_item = {k: v for k, v in path_item.items() if k not in HTTP_METHODS}
    new_item.update({m: path_item[m] for m in wanted})
    operations = [path_item[m] for m in wanted]

    out = {k: spec[k] for k in ("openapi", "swagger", "info", "servers", "host", "basePath",
                                "schemes", "consumes", "produces", "security") if k in spec}
    out["paths"] = {path: copy.deepcopy(new_item)}

    refs: set[str] = set()
    collect_refs(new_item, spec, refs)
    for ref in sorted(refs):
        set_pointer(out, ref, resolve_pointer(spec, ref))

    # Security schemes are referenced by name, not by $ref, so copy them separately.
    is_swagger2 = "swagger" in spec
    schemes_src = spec.get("securityDefinitions", {}) if is_swagger2 else \
        spec.get("components", {}).get("securitySchemes", {})
    schemes = {n: schemes_src[n] for n in used_security_schemes(spec, operations) if n in schemes_src}
    if schemes:
        if is_swagger2:
            out["securityDefinitions"] = schemes
        else:
            out.setdefault("components", {})["securitySchemes"] = schemes

    tag_names = {t for op in operations for t in op.get("tags", [])}
    tags = [t for t in spec.get("tags", []) if t.get("name") in tag_names]
    if tags:
        out["tags"] = tags

    return out


# --- Markdown ---------------------------------------------------------------

def _cell(value) -> str:
    # Pipes and line breaks would split a Markdown table cell.
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", "<br>")


def _anchor(name: str) -> str:
    # Matches how GitHub turns a heading into an anchor.
    kept = "".join(c for c in name.lower() if c.isalnum() or c in " -_")
    return kept.replace(" ", "-")


def _ref_name(ref: str) -> str:
    return ref.rsplit("/", 1)[-1].replace("~1", "/").replace("~0", "~")


def _deref(spec: dict, node):
    # Parameters, responses and request bodies may themselves be $refs; show their content.
    seen = set()
    while isinstance(node, dict) and isinstance(node.get("$ref"), str) and node["$ref"].startswith("#/"):
        if node["$ref"] in seen:
            break
        seen.add(node["$ref"])
        node = resolve_pointer(spec, node["$ref"])
    return node


def type_label(schema) -> str:
    if not isinstance(schema, dict) or not schema:
        return "any"
    if "$ref" in schema:
        name = _ref_name(schema["$ref"])
        return f"[{name}](#{_anchor(name)})"
    for key, sep in (("allOf", " & "), ("oneOf", " \\| "), ("anyOf", " \\| ")):
        if key in schema:
            return sep.join(type_label(s) for s in schema[key])
    kind = schema.get("type", "object")
    if isinstance(kind, list):
        kind = " \\| ".join(kind)
    if kind == "array":
        label = f"array of {type_label(schema.get('items'))}"
    elif kind == "object" and "additionalProperties" in schema and not schema.get("properties"):
        value = schema["additionalProperties"]
        label = f"map of {type_label(value) if isinstance(value, dict) else 'any'}"
    else:
        label = kind
    if "format" in schema:
        label += f" ({schema['format']})"
    if "enum" in schema:
        label += " — one of: " + ", ".join(f"`{v}`" for v in schema["enum"])
    if schema.get("nullable"):
        label += ", nullable"
    return label


def _properties_table(schema: dict) -> list[str]:
    required = set(schema.get("required", []))
    lines = ["| Property | Type | Required | Description |", "| --- | --- | --- | --- |"]
    for name, prop in schema.get("properties", {}).items():
        prop = prop if isinstance(prop, dict) else {}
        lines.append(f"| `{name}` | {_cell(type_label(prop))} | {'yes' if name in required else 'no'} "
                     f"| {_cell(prop.get('description', ''))} |")
    return lines


def _schema_section(name: str, schema: dict) -> list[str]:
    lines = [f"### {name}", ""]
    if schema.get("description"):
        lines += [schema["description"], ""]
    if schema.get("properties"):
        lines += _properties_table(schema) + [""]
    for key, word in (("allOf", "All of"), ("oneOf", "One of"), ("anyOf", "Any of")):
        if key in schema:
            lines += [f"{word}:", ""]
            for part in schema[key]:
                lines.append(f"- {type_label(part)}")
            lines.append("")
            for part in schema[key]:
                if isinstance(part, dict) and part.get("properties"):
                    lines += _properties_table(part) + [""]
    if not schema.get("properties") and not any(k in schema for k in ("allOf", "oneOf", "anyOf")):
        lines += [f"Type: {type_label(schema)}", ""]
    if "example" in schema:
        lines += ["Example:", "", "```json", json.dumps(schema["example"], indent=2, ensure_ascii=False), "```", ""]
    return lines


def _parameters_section(spec: dict, params: list) -> list[str]:
    rows = [p for p in (_deref(spec, p) for p in params) if p.get("in") != "body"]
    if not rows:
        return []
    lines = ["#### Parameters", "", "| Name | In | Type | Required | Description |", "| --- | --- | --- | --- | --- |"]
    for p in rows:
        # OpenAPI 3 puts the type in "schema"; Swagger 2 puts it on the parameter itself.
        schema = p.get("schema", p)
        lines.append(f"| `{p.get('name')}` | {p.get('in')} | {_cell(type_label(schema))} "
                     f"| {'yes' if p.get('required') else 'no'} | {_cell(p.get('description', ''))} |")
    return lines + [""]


def _content_lines(content: dict) -> list[str]:
    lines = []
    for media_type, media in content.items():
        lines.append(f"- `{media_type}`: {type_label(media.get('schema'))}")
    return lines


def _request_section(spec: dict, op: dict, params: list) -> list[str]:
    body = _deref(spec, op.get("requestBody")) if op.get("requestBody") else None
    swagger_body = next((p for p in (_deref(spec, p) for p in params) if p.get("in") == "body"), None)
    if not body and not swagger_body:
        return []
    lines = ["#### Request body", ""]
    if body:
        if body.get("description"):
            lines += [body["description"], ""]
        lines.append(f"Required: {'yes' if body.get('required') else 'no'}")
        lines += [""] + _content_lines(body.get("content", {}))
    else:
        if swagger_body.get("description"):
            lines += [swagger_body["description"], ""]
        lines.append(f"Required: {'yes' if swagger_body.get('required') else 'no'}")
        consumes = op.get("consumes", spec.get("consumes", ["application/json"]))
        lines += [""] + [f"- `{c}`: {type_label(swagger_body.get('schema'))}" for c in consumes]
    return lines + [""]


def _responses_section(spec: dict, op: dict) -> list[str]:
    responses = op.get("responses", {})
    if not responses:
        return []
    lines = ["#### Responses", "", "| Status | Description | Body |", "| --- | --- | --- |"]
    for status, response in responses.items():
        response = _deref(spec, response)
        if "content" in response:
            body = "<br>".join(f"`{m}`: {type_label(c.get('schema'))}" for m, c in response["content"].items())
        elif "schema" in response:
            body = type_label(response["schema"])
        else:
            body = "—"
        lines.append(f"| {status} | {_cell(response.get('description', ''))} | {body} |")
    return lines + [""]


def _security_section(spec: dict, op: dict) -> list[str]:
    requirements = op.get("security", spec.get("security"))
    if requirements is None:
        return []
    if not requirements:
        return ["#### Security", "", "None (public endpoint).", ""]
    schemes = spec.get("securityDefinitions") or spec.get("components", {}).get("securitySchemes", {})
    lines = ["#### Security", ""]
    for requirement in requirements:
        if not requirement:
            lines.append("- None (optional authentication)")
            continue
        parts = []
        for name, scopes in requirement.items():
            scheme = schemes.get(name, {})
            detail = scheme.get("scheme") or scheme.get("type", "")
            if scheme.get("type") == "apiKey":
                detail = f"API key in {scheme.get('in')} `{scheme.get('name')}`"
            scope_text = f" (scopes: {', '.join(scopes)})" if scopes else ""
            parts.append(f"`{name}` — {detail}{scope_text}")
        lines.append("- " + " and ".join(parts))
    return lines + [""]


def to_markdown(spec: dict) -> str:
    info = spec.get("info", {})
    lines = [f"# {info.get('title', 'API')}", ""]
    if info.get("version"):
        lines += [f"Version: {info['version']}", ""]
    servers = [s.get("url") for s in spec.get("servers", [])]
    if not servers and "host" in spec:
        servers = [f"{(spec.get('schemes') or ['https'])[0]}://{spec['host']}{spec.get('basePath', '')}"]
    if servers:
        lines += ["Servers:", ""] + [f"- `{url}`" for url in servers] + [""]

    for path, item in spec.get("paths", {}).items():
        shared_params = item.get("parameters", [])
        for method in (m for m in item if m in HTTP_METHODS):
            op = item[method]
            lines += [f"## {method.upper()} `{path}`", ""]
            if op.get("deprecated"):
                lines += ["> **Deprecated**", ""]
            for key in ("summary", "description"):
                if op.get(key):
                    lines += [op[key], ""]
            if op.get("operationId"):
                lines += [f"Operation ID: `{op['operationId']}`", ""]
            # Operation parameters override path parameters with the same name and location.
            params = {(p.get("name"), p.get("in")): p for p in (_deref(spec, p) for p in shared_params)}
            params.update({(p.get("name"), p.get("in")): p for p in (_deref(spec, p) for p in op.get("parameters", []))})
            params = list(params.values())
            lines += _parameters_section(spec, params)
            lines += _request_section(spec, op, params)
            lines += _responses_section(spec, op)
            lines += _security_section(spec, op)

    schemas = spec.get("definitions") or spec.get("components", {}).get("schemas", {})
    if schemas:
        lines += ["## Schemas", ""]
        for name, schema in schemas.items():
            lines += _schema_section(name, schema)

    return "\n".join(lines).rstrip() + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Export one endpoint from an OpenAPI document.")
    parser.add_argument("spec", type=Path, help="OpenAPI/Swagger file (.json, .yaml or .yml)")
    parser.add_argument("path", help="Endpoint path exactly as in the spec, e.g. /users/{id}")
    parser.add_argument("-m", "--method", action="append",
                        help="HTTP method to keep (repeatable). Default: all methods of the path")
    parser.add_argument("-o", "--output", type=Path,
                        help="Output file (.json, .yaml or .md). Default: stdout")
    parser.add_argument("-f", "--format", choices=["json", "yaml", "markdown"],
                        help="Output format. Default: from the output file's extension, else json")
    parser.add_argument("-c", "--clipboard", action="store_true",
                        help="Copy the output to the clipboard instead of printing it (also with -o)")
    args = parser.parse_args()

    fmt = args.format or (FORMAT_BY_SUFFIX.get(args.output.suffix.lower(), "json") if args.output else "json")
    spec = load_spec(args.spec)
    result = export_endpoint(spec, args.path, args.method)
    text = render(result, fmt)
    if args.output:
        args.output.write_text(text, encoding="utf-8")
        print(f"Wrote {args.output}", file=sys.stderr)
    if args.clipboard:
        copy_to_clipboard(text)
        print("Copied to clipboard", file=sys.stderr)
    if not args.output and not args.clipboard:
        print_text(text)


if __name__ == "__main__":
    main()
