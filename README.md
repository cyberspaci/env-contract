# env-contract

A small, dependency-free Python 3 CLI that checks whether an application's environment satisfies a JSON contract. It is useful in CI, local development, containers, and deployment preflight checks: fail early on missing configuration or malformed values, without exposing credentials in logs.

- Python 3.9+; standard library only
- Reads the current process environment by default
- Reads a dotenv-style file only when you explicitly pass `--env-file`
- Never prints environment values, even when validation fails
- Does not execute shell syntax, expand variables, call a service, or install anything

## Quick start

Create `env.schema.json`:

```json
{
  "title": "Web service configuration",
  "variables": {
    "DATABASE_URL": {"required": true, "type": "string", "non_empty": true},
    "PORT": {"required": true, "type": "integer", "minimum": 1, "maximum": 65535},
    "DEBUG": {"required": false, "type": "boolean"},
    "LOG_LEVEL": {"required": false, "type": "string", "choices": ["debug", "info", "warning", "error"]}
  }
}
```

Check the shell's current environment (no `.env` file is discovered or opened automatically):

```sh
DATABASE_URL='postgres://localhost/app' PORT=8080 python3 env_contract.py env.schema.json
```

Check a file only by opting in:

```sh
python3 env_contract.py env.schema.json --env-file .env
```

A valid run exits `0`; a contract violation (missing required value or invalid type/constraint) exits `1`; an invalid schema or unreadable input exits `2`. `--help` and `--version` are also available. The standalone script is directly executable on Unix (`chmod +x env_contract.py`) or may be called with `python3`.

## Contract format

The top-level JSON object has a required, non-empty `variables` object. Optional top-level fields are `$schema`, `title`, and `description`. Each key under `variables` is an environment variable name (`[A-Za-z_][A-Za-z0-9_]*`) and each value is an object with:

- `required` (required boolean): whether absence is an error
- `type` (required): `string`, `integer`, `number`, or `boolean`
- `minimum` / `maximum`: inclusive numeric bounds for `integer` or `number`
- `min_length` / `max_length`: inclusive character-count bounds for `string`
- `non_empty` (boolean): reject empty or whitespace-only strings
- `choices`: non-empty list of permitted strings

String values are checked as given (not trimmed); numeric and boolean values are parsed after trimming surrounding whitespace. Booleans accept `true` or `false`, case-insensitively. Numbers must be finite. Unrecognized fields and incompatible constraints are schema errors. Optional variables that are absent are skipped; present optional variables are validated normally.

## Explicit dotenv file behavior

`--env-file` accepts blank lines, full-line `#` comments, `NAME=VALUE`, and an optional `export ` prefix. Matching single or double quotes around the entire value are removed. It does not process escapes, inline comments, command substitutions, or `$VAR` expansion; values remain literal. Duplicate names and malformed lines are errors. Treat the file as sensitive yourself—this tool does not print it, but does not change its filesystem permissions.

## Safe output

Diagnostics may include variable names and failed rules, but never supplied values. Do not put secrets in variable names or schema descriptions. The tool validates configuration only; it does not connect to your database or prove that credentials work.

## Tests

Run the offline standard-library test suite:

```sh
python3 -m unittest discover -s tests -v
```

No dependencies, network access, credentials, or service setup are needed.
