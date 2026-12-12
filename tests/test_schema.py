"""命令发现与实际 argparse 注册保持一致。"""
import argparse
from unittest.mock import patch

from scripts.generate_command_index import DESTINATION, render
from test_extensions import ExtensionCase
from xjtu_agent import __version__
from xjtu_agent.cli import build_parser
from xjtu_agent.command_schema import describe


class CommandSchema(ExtensionCase):
    def test_bundled_index_matches_parser(self):
        self.assertEqual(DESTINATION.read_text(encoding="utf-8"), render(),
                         "请运行 python -m scripts.generate_command_index 同步随包命令索引")
        instructions = (DESTINATION.parents[1] / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("references/index.md", instructions)
        self.assertIn(f"对应 CLI `{__version__}`", instructions)

    def schema(self, path):
        return self.invoke(["schema", *path.split()])["data"]

    def test_offline_and_compatible(self):
        with (patch("socket.socket.connect", side_effect=AssertionError),
              patch("xjtu_agent.store.account", side_effect=AssertionError),
              patch("xjtu_agent.cli.dispatch", side_effect=AssertionError)):
            root = self.schema("")
            self.assertEqual(root["global_position"], "any_level")
            self.assertEqual({p["name"] for p in root["global_options"]},
                             {"--mock", "--json", "--profile", "--network", "--auto-login"})
            self.assertEqual(self.invoke(["--mock", "schema", "lms archive"])["data"], self.schema("lms archive"))
            self.assertTrue(self.schema("lms")["commands"])
            self.assertIsInstance(self.invoke(["--help"])["data"], str)
            err = self.invoke(["schema", "lms", "unknown"], 2)
            self.assertEqual(err["error"]["code"], "INVALID_ARGUMENT")
            self.assertFalse(list(self.root.iterdir()))

    def test_all_commands_and_options(self):
        parser = build_parser()

        def compare(node, tree):
            groups = [a for a in node._actions if isinstance(a, argparse._SubParsersAction)]
            if groups:
                children = {entry["path"][-1]: entry for entry in tree["commands"]}
                self.assertEqual(set(children), set(groups[0].choices))
                for name, sub in groups[0].choices.items():
                    compare(sub, children[name])
                return
            desc = describe(parser, tree["path"])
            self.assertEqual(desc["policy"], tree["policy"])
            params = {p["name"]: p for p in desc["parameters"]}
            expected = {a.option_strings[-1] if a.option_strings else a.dest: a for a in node._actions
                        if a.dest not in {"help", "profile", "network"}}
            self.assertEqual(set(params), set(expected))
            for name, arg in expected.items():
                self.assertEqual(params[name]["required"], arg.required and arg.nargs != "*")
                self.assertEqual(params[name]["choices"], arg.choices)
                self.assertEqual(params[name]["default"], arg.default)

        compare(parser, self.schema(""))

    def test_conditions(self):
        tasks = self.schema("lms assignments list")
        self.assertFalse(tasks["policy"]["writes_campus"])
        self.assertTrue(tasks["policy"]["requires_login"])
        self.assertIn(dict(kind="conflicts", option="--unknown", with_any=["--pending", "--overdue"]),
                      tasks["constraints"])
        self.assertTrue(any(c.get("start") == "--due-from" and c.get("end") == "--due-to"
                            and c["inclusive"] for c in tasks["constraints"]))
        archive = self.schema("lms archive")
        self.assertIn(dict(kind="exactly_one", options=["--course-id", "--all"]), archive["constraints"])
        self.assertIn(dict(kind="required_unless", option="--output", unless="--dry-run"), archive["constraints"])
        policy = self.schema("library reserve")["policy"]
        self.assertTrue(policy["writes_campus"] and policy["requires_confirmation"])
        self.assertEqual(policy["preview"]["confirm"], ["--confirm", "--preview-id"])
        self.assertTrue(any(c.get("if_present") == "--preview" and not c["writes_campus"]
                            for c in policy["conditions"]))
        pay = self.schema("venues pay")["policy"]
        self.assertTrue(pay["user_handoff"])
        self.assertFalse(pay["writes_campus"])
        self.assertTrue(any(p["name"] == "--file" and p["repeatable"]
                            for p in self.schema("lms assignments submit")["parameters"]))
        self.assertTrue(any(p["name"] == "--course-id" and p["type"] == "integer"
                            for p in tasks["parameters"]))
