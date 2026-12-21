#!/usr/bin/env python3
"""
Unit tests for RepoSkeletonizer (Python, Go, and TypeScript skeletonization).
"""

import os
import sys
import unittest
import tempfile
import shutil

# Ensure scripts directory is in sys.path
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ngpowers.sdlc import repo_skeletonizer
from ngpowers.sdlc.repo_skeletonizer import RepoSkeletonizer, PythonSkeletonizer, GoSkeletonizer, TypeScriptSkeletonizer


class TestRepoSkeletonizer(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.skeletonizer = RepoSkeletonizer(project_root=self.test_dir)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_python_skeletonization(self):
        py_code = '''"""Module docstring."""
import os
from typing import List, Optional

class UserService:
    """Manages users."""
    def __init__(self, db_url: str):
        self.db = connect(db_url)
        self.cache = {}

    def get_user(self, user_id: int) -> Optional[dict]:
        """Fetch user by id."""
        # complex logic
        x = 1 + 2
        return {"id": user_id}

def standalone_helper(val: str) -> bool:
    return len(val) > 0
'''
        skel = PythonSkeletonizer.skeletonize(py_code)
        self.assertIn("class UserService", skel)
        self.assertIn("def get_user(self, user_id: int) -> Optional[dict]:", skel)
        self.assertIn("def standalone_helper(val: str) -> bool:", skel)
        # Check that inner implementation is truncated
        self.assertNotIn("self.cache = {}", skel)
        self.assertNotIn("x = 1 + 2", skel)
        self.assertIn("...", skel)

    def test_go_skeletonization(self):
        go_code = '''package service

import (
    "context"
    "fmt"
)

// User represents a domain user.
type User struct {
    ID   string
    Name string
}

type UserRepository interface {
    FindByID(ctx context.Context, id string) (*User, error)
}

func (s *UserService) GetUser(ctx context.Context, id string) (*User, error) {
    if id == "" {
        return nil, fmt.Errorf("empty id")
    }
    return s.repo.FindByID(ctx, id)
}
'''
        skel = GoSkeletonizer.skeletonize(go_code)
        self.assertIn("package service", skel)
        self.assertIn("type User struct {", skel)
        self.assertIn("type UserRepository interface {", skel)
        self.assertIn("func (s *UserService) GetUser(ctx context.Context, id string) (*User, error) { ... }", skel)
        # Check that body logic is stripped
        self.assertNotIn("fmt.Errorf(\"empty id\")", skel)

    def test_typescript_skeletonization(self):
        ts_code = '''import { Request, Response } from 'express';

export interface AuthConfig {
    secret: string;
    expiresIn: number;
}

export type AuthToken = string;

export class AuthController {
    private secret: string;

    constructor(cfg: AuthConfig) {
        this.secret = cfg.secret;
    }

    public async login(req: Request, res: Response): Promise<void> {
        const body = req.body;
        // Do auth
        res.json({ ok: true });
    }
}

export async function verifyToken(token: string): Promise<boolean> {
    return token.startsWith("ey");
}
'''
        skel = TypeScriptSkeletonizer.skeletonize(ts_code)
        self.assertIn("export interface AuthConfig", skel)
        self.assertIn("export type AuthToken", skel)
        self.assertIn("export class AuthController", skel)
        self.assertIn("export async function verifyToken(token: string): Promise<boolean> { ... }", skel)
        # Check that body details are stripped
        self.assertNotIn("res.json({ ok: true })", skel)
        self.assertNotIn("return token.startsWith", skel)

    def test_repo_skeletonizer_paths(self):
        py_file = os.path.join(self.test_dir, "handler.py")
        with open(py_file, "w", encoding="utf-8") as f:
            f.write("def handle(req):\n    x = 1\n    y = 2\n    return x + y\n")

        res = self.skeletonizer.skeletonize_paths([self.test_dir])
        self.assertEqual(res["files_count"], 1)
        self.assertIn("handler.py", res["markdown"])
        self.assertIn("def handle(req):", res["markdown"])
        self.assertIn("tokens_saved", res)
        self.assertGreaterEqual(res["raw_tokens_estimated"], 0)

    def test_go_multiline_signature_skeletonization(self):
        go_code = '''package order

func (s *OrderService) CreateOrder(
    ctx context.Context,
    userID string,
    items []OrderItem,
) (*Order, error) {
    if len(items) == 0 {
        return nil, ErrEmptyOrder
    }
    return s.repo.Save(ctx, userID, items)
}

func HelperAfterMultiline() string {
    return "ok"
}
'''
        skel = GoSkeletonizer.skeletonize(go_code)
        self.assertIn("func (s *OrderService) CreateOrder(ctx context.Context, userID string, items []OrderItem) (*Order, error) { ... }", skel)
        self.assertNotIn("ErrEmptyOrder", skel)
        self.assertIn("func HelperAfterMultiline() string { ... }", skel)

    def test_typescript_multiline_and_object_typed_property(self):
        ts_code = '''export class TradingEngine {
    private options: {
        host: string;
        port: number;
    };

    public async submitOrder(
        symbol: string,
        quantity: number,
    ): Promise<boolean> {
        const res = await fetch(symbol);
        return res.ok;
    }

    public getStatus(): string {
        return "READY";
    }
}
'''
        skel = TypeScriptSkeletonizer.skeletonize(ts_code)
        self.assertIn("export class TradingEngine {", skel)
        self.assertIn("public async submitOrder(symbol: string, quantity: number): Promise<boolean>;", skel)
        self.assertIn("public getStatus(): string;", skel)
        self.assertNotIn("await fetch(symbol)", skel)
        self.assertNotIn('return "READY"', skel)

    def test_generate_code_map_excludes_depends_on_files(self):
        import tempfile
        import yaml

        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, ".ngpowers"), exist_ok=True)
            os.makedirs(os.path.join(tmp, "shared-sdk", "src"), exist_ok=True)
            os.makedirs(os.path.join(tmp, "service-a", "src"), exist_ok=True)
            with open(os.path.join(tmp, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump({
                    "version": "2.0",
                    "components": {
                        "shared-sdk": {"path": "shared-sdk"},
                        "service-a": {"path": "service-a", "depends_on": ["shared-sdk"]},
                    },
                }, f)
            with open(os.path.join(tmp, "shared-sdk", "src", "alpha.py"), "w", encoding="utf-8") as f:
                f.write("def shared_helper():\n    return 1\n")
            with open(os.path.join(tmp, "service-a", "src", "handler.py"), "w", encoding="utf-8") as f:
                f.write("def service_handler():\n    return 2\n")

            res = repo_skeletonizer.generate_code_map("service-a", project_root=tmp, max_lines=200)
            self.assertEqual(res["status"], "ok")
            with open(res["output_path"], "r", encoding="utf-8") as f:
                content = f.read()
            self.assertIn("service-a/src/handler.py", content)
            self.assertIn("def service_handler():", content)
            self.assertNotIn("shared-sdk/src/alpha.py", content)


if __name__ == "__main__":
    unittest.main()
