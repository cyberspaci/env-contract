import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import env_contract as ec  # noqa: E402


class SchemaTests(unittest.TestCase):
    def setUp(self):
        self.valid = {"variables": {"TOKEN": {"required": True, "type": "string"}}}

    def test_valid_minimal_schema(self):
        self.assertEqual(ec.validate_schema(self.valid)["TOKEN"]["type"], "string")

    def test_rejects_non_object_schema(self):
        with self.assertRaises(ec.ContractInputError):
            ec.validate_schema([])

    def test_rejects_missing_variables(self):
        with self.assertRaises(ec.ContractInputError):
            ec.validate_schema({})

    def test_rejects_empty_variables(self):
        with self.assertRaises(ec.ContractInputError):
            ec.validate_schema({"variables": {}})

    def test_rejects_unknown_top_level_field(self):
        with self.assertRaises(ec.ContractInputError):
            ec.validate_schema({"variables": self.valid["variables"], "oops": 1})

    def test_rejects_bad_variable_name(self):
        with self.assertRaises(ec.ContractInputError):
            ec.validate_schema({"variables": {"BAD-NAME": {"required": True, "type": "string"}}})

    def test_requires_required_boolean(self):
        with self.assertRaises(ec.ContractInputError):
            ec.validate_schema({"variables": {"X": {"type": "string"}}})

    def test_rejects_unknown_variable_field(self):
        with self.assertRaises(ec.ContractInputError):
            ec.validate_schema({"variables": {"X": {"required": True, "type": "string", "regex": ".*"}}})

    def test_rejects_unknown_type(self):
        with self.assertRaises(ec.ContractInputError):
            ec.validate_schema({"variables": {"X": {"required": True, "type": "secret"}}})

    def test_rejects_non_string_type_without_traceback(self):
        with self.assertRaises(ec.ContractInputError):
            ec.validate_schema({"variables": {"X": {"required": True, "type": []}}})

    def test_rejects_inverted_numeric_bounds(self):
        with self.assertRaises(ec.ContractInputError):
            ec.validate_schema({"variables": {"X": {"required": True, "type": "integer", "minimum": 3, "maximum": 2}}})

    def test_rejects_boolean_as_numeric_bound(self):
        with self.assertRaises(ec.ContractInputError):
            ec.validate_schema({"variables": {"X": {"required": True, "type": "number", "minimum": True}}})

    def test_rejects_invalid_string_bound(self):
        with self.assertRaises(ec.ContractInputError):
            ec.validate_schema({"variables": {"X": {"required": True, "type": "string", "min_length": -1}}})

    def test_rejects_string_constraints_on_number(self):
        with self.assertRaises(ec.ContractInputError):
            ec.validate_schema({"variables": {"X": {"required": True, "type": "integer", "non_empty": True}}})

    def test_rejects_empty_choices(self):
        with self.assertRaises(ec.ContractInputError):
            ec.validate_schema({"variables": {"X": {"required": True, "type": "string", "choices": []}}})

    def test_schema_file_invalid_json_has_location(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            path.write_text("{oops", encoding="utf-8")
            with self.assertRaisesRegex(ec.ContractInputError, "line 1, column"):
                ec.load_schema(path)


class ValidationTests(unittest.TestCase):
    def test_missing_required_is_reported(self):
        errors = ec.validate_environment({"TOKEN": {"required": True, "type": "string"}}, {})
        self.assertEqual(errors, ["TOKEN: required variable is missing"])

    def test_absent_optional_is_accepted(self):
        self.assertEqual(ec.validate_environment({"X": {"required": False, "type": "integer"}}, {}), [])

    def test_present_optional_is_validated(self):
        errors = ec.validate_environment({"X": {"required": False, "type": "integer"}}, {"X": "bad"})
        self.assertEqual(errors, ["X: must be an integer"])

    def test_integer_validation_and_bounds(self):
        spec = {"required": True, "type": "integer", "minimum": 1, "maximum": 4}
        self.assertEqual(ec.validate_environment({"PORT": spec}, {"PORT": "004"}), [])
        self.assertIn("at most 4", ec.validate_environment({"PORT": spec}, {"PORT": "5"})[0])

    def test_integer_rejects_fraction(self):
        self.assertEqual(ec._parse_value("N", "1.2", {"type": "integer"})[1], "must be an integer")

    def test_number_accepts_exponent(self):
        self.assertIsNone(ec._parse_value("N", "1.25e2", {"type": "number", "minimum": 100})[1])

    def test_number_rejects_infinity(self):
        self.assertEqual(ec._parse_value("N", "inf", {"type": "number"})[1], "must be a number")

    def test_boolean_accepts_case_and_whitespace(self):
        self.assertEqual(ec._parse_value("FLAG", " TRUE ", {"type": "boolean"})[0], True)

    def test_boolean_rejects_ambiguous_values(self):
        self.assertEqual(ec._parse_value("FLAG", "yes", {"type": "boolean"})[1], "must be true or false")

    def test_non_empty_rejects_whitespace(self):
        self.assertEqual(ec._parse_value("TOKEN", "  ", {"type": "string", "non_empty": True})[1], "must not be empty")

    def test_string_length_limits(self):
        spec = {"type": "string", "min_length": 2, "max_length": 3}
        self.assertIsNone(ec._parse_value("X", "ab", spec)[1])
        self.assertIn("at most 3", ec._parse_value("X", "abcd", spec)[1])

    def test_string_choices(self):
        self.assertIsNone(ec._parse_value("MODE", "safe", {"type": "string", "choices": ["safe", "fast"]})[1])
        self.assertIn("allowed choices", ec._parse_value("MODE", "unsafe", {"type": "string", "choices": ["safe"]})[1])

    def test_diagnostics_never_contain_supplied_secret(self):
        secret = "DO_NOT_LEAK_1234"
        errors = ec.validate_environment({"API_TOKEN": {"required": True, "type": "integer"}}, {"API_TOKEN": secret})
        self.assertNotIn(secret, " ".join(errors))


class EnvFileTests(unittest.TestCase):
    def test_reads_literal_values_comments_and_export(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("# comment\nexport PORT=8000\nNAME='a b'\nURL=$NO_EXPANSION\n", encoding="utf-8")
            self.assertEqual(ec.load_env_file(path), {"PORT": "8000", "NAME": "a b", "URL": "$NO_EXPANSION"})

    def test_duplicate_name_is_rejected_without_value(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("TOKEN=first-secret\nTOKEN=second-secret\n", encoding="utf-8")
            with self.assertRaises(ec.ContractInputError) as caught:
                ec.load_env_file(path)
            self.assertNotIn("first-secret", str(caught.exception))
            self.assertNotIn("second-secret", str(caught.exception))

    def test_malformed_line_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("not-an-assignment\n", encoding="utf-8")
            with self.assertRaisesRegex(ec.ContractInputError, "line 1"):
                ec.load_env_file(path)

    def test_unmatched_quote_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("TOKEN='secret\n", encoding="utf-8")
            with self.assertRaises(ec.ContractInputError):
                ec.load_env_file(path)


class CliTests(unittest.TestCase):
    def run_cli(self, schema, *args, env=None):
        with tempfile.TemporaryDirectory() as directory:
            schema_path = Path(directory) / "schema.json"
            schema_path.write_text(json.dumps(schema), encoding="utf-8")
            command = [sys.executable, str(ROOT / "env_contract.py"), str(schema_path), *args]
            return subprocess.run(command, capture_output=True, text=True, env=env, check=False)

    def test_cli_success_and_exit_zero(self):
        result = self.run_cli({"variables": {"PORT": {"required": True, "type": "integer"}}}, env={"PORT": "8080", "PATH": os.environ.get("PATH", "")})
        self.assertEqual(result.returncode, ec.EXIT_OK)
        self.assertIn("satisfied", result.stdout)

    def test_cli_violation_exit_one_and_secret_redaction(self):
        secret = "top-secret-value"
        result = self.run_cli({"variables": {"TOKEN": {"required": True, "type": "integer"}}}, env={"TOKEN": secret, "PATH": os.environ.get("PATH", "")})
        self.assertEqual(result.returncode, ec.EXIT_VIOLATION)
        self.assertNotIn(secret, result.stdout + result.stderr)

    def test_cli_schema_error_exit_two(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            path.write_text("{", encoding="utf-8")
            result = subprocess.run([sys.executable, str(ROOT / "env_contract.py"), str(path)], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, ec.EXIT_INPUT_ERROR)

    def test_env_file_is_not_read_unless_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            schema = Path(directory) / "schema.json"
            envfile = Path(directory) / ".env"
            schema.write_text(json.dumps({"variables": {"ONLY_IN_FILE": {"required": True, "type": "string"}}}), encoding="utf-8")
            envfile.write_text("ONLY_IN_FILE=present\n", encoding="utf-8")
            command = [sys.executable, str(ROOT / "env_contract.py"), str(schema)]
            baseline = subprocess.run(command, capture_output=True, text=True, env={"PATH": os.environ.get("PATH", "")}, check=False)
            explicit = subprocess.run(command + ["--env-file", str(envfile)], capture_output=True, text=True, check=False)
        self.assertEqual(baseline.returncode, ec.EXIT_VIOLATION)
        self.assertEqual(explicit.returncode, ec.EXIT_OK)

    def test_cli_help_and_version(self):
        help_result = subprocess.run([sys.executable, str(ROOT / "env_contract.py"), "--help"], capture_output=True, text=True, check=False)
        version_result = subprocess.run([sys.executable, str(ROOT / "env_contract.py"), "--version"], capture_output=True, text=True, check=False)
        self.assertEqual(help_result.returncode, 0)
        self.assertEqual(version_result.stdout.strip(), "env-contract 1.0.0")


if __name__ == "__main__":
    unittest.main()
