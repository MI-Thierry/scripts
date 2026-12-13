# openapi-export-endpoint

Exports one endpoint from an OpenAPI 3.x or Swagger 2.0 document, either as a smaller spec that is still valid (JSON or YAML) or as Markdown documentation.

The spec output keeps:

- `openapi`/`swagger`, `info`, `servers` (or `host`/`basePath`/`schemes`) and the global `security`
- the chosen path with the chosen methods, plus path-level keys such as shared `parameters`
- every component the endpoint references through `$ref` (schemas, parameters, responses, request bodies...), followed all the way down
- the security schemes the endpoint uses (they are referenced by name, not by `$ref`)
- the tags the endpoint uses

The Markdown output documents the same content: a section per method with its summary, parameters, request body, responses and security, then a **Schemas** section with a property table for each schema the endpoint uses. Schema names in the tables link to their section.

## Requirements

- Python 3.10+
- [PyYAML](https://pypi.org/project/PyYAML/) for YAML input or output only: `pip install pyyaml`
- For `--clipboard`: nothing on Windows (`clip`) or macOS (`pbcopy`). On Linux, one of `wl-copy` (wl-clipboard), `xclip` or `xsel`

## Usage

```
python export_endpoint.py <spec> <path> [-m METHOD]... [-o OUTPUT] [-f FORMAT] [-c]
```

| Argument | Description |
| --- | --- |
| `spec` | The OpenAPI/Swagger file (`.json`, `.yaml` or `.yml`) |
| `path` | The endpoint path exactly as it appears in the spec, for example `/users/{id}` |
| `-m`, `--method` | An HTTP method to keep. Repeat it to keep several. Default: every method of the path |
| `-o`, `--output` | The output file. Default: stdout |
| `-f`, `--format` | `json`, `yaml` or `markdown`. Default: taken from the output file's extension (`.json`, `.yaml`/`.yml`, `.md`/`.markdown`), otherwise `json` |
| `-c`, `--clipboard` | Copy the output to the clipboard instead of printing it. With `-o`, the file is written and the output is copied too |

### Examples

```
# All methods of the path, printed as JSON
python export_endpoint.py openapi.json /airtime/prepare

# Only POST, written to a file
python export_endpoint.py openapi.json /airtime/prepare -m post -o prepare.json

# GET and PUT, written as YAML
python export_endpoint.py openapi.yaml /users/{id} -m get -m put -o user.yaml

# Markdown documentation, written to a file
python export_endpoint.py openapi.json /airtime/prepare -o prepare.md

# Markdown documentation, printed
python export_endpoint.py openapi.json /airtime/prepare -f markdown

# Markdown documentation, copied to the clipboard
python export_endpoint.py openapi.json /airtime/prepare -f markdown -c

# Only POST as JSON, saved to a file and copied to the clipboard
python export_endpoint.py openapi.json /airtime/prepare -m post -o prepare.json -c
```

## Notes

- If the path is not in the spec, the script exits with an error and suggests similar paths. If a method is not on the path, it lists the methods that are.
- The script only follows references inside the same document (`#/...`). References to other files are copied as they are.
- **Git Bash on Windows** turns arguments that start with `/` into Windows paths (`/airtime/prepare` becomes `C:/Program Files/Git/airtime/prepare`). Run the script from PowerShell or cmd, or put `MSYS_NO_PATHCONV=1` in front of the command.
