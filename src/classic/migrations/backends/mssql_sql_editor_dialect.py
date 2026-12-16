# Copyright 2015 Oliver Cope
# Copyright 2026 Sergey Variasov
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""SQL Server batch splitting, independent of the database driver.

Original implementation for Classic Migrations; no upstream code copied.
"""
from __future__ import annotations

import re

from classic.migrations.backends.pymssql import PyMSSQLBackend
from classic.migrations.exceptions import BadMigration
from classic.migrations.migrations import SQLStatements

_GO = re.compile(r'^[ \t]*go(?=$|[ \t\r\n;+-]|/\*|--)', re.I | re.ASCII)
_COUNT = re.compile(r'[0-9]+', re.ASCII)
MAX_REPEAT = 10000


class BatchSyntaxError(ValueError):
    """Invalid batch delimiter or unterminated lexical construct."""


def _scan(line: str, state: str, depth: int) -> tuple[str, int, bool]:
    """Return lexical state, comment depth and presence of non-comment SQL."""
    i = 0
    has_sql = state in ('single', 'double', 'bracket')
    while i < len(line):
        ch = line[i]
        pair = line[i:i + 2]
        if state == 'block':
            if pair == '/*':
                depth += 1
                i += 2
                continue
            if pair == '*/':
                depth -= 1
                if not depth:
                    state = 'normal'
                i += 2
                continue
        elif state != 'normal':
            end = {'single': "'", 'double': '"', 'bracket': ']'}[state]
            if ch == end:
                if pair == end * 2:
                    i += 2
                    continue
                state = 'normal'
        elif pair == '--':
            break
        elif pair == '/*':
            state, depth = 'block', 1
            i += 2
            continue
        elif ch in "'\"[":
            state = {"'": 'single', '"': 'double', '[': 'bracket'}[ch]
            has_sql = True
        elif not ch.isspace():
            has_sql = True
        i += 1
    return state, depth, has_sql


def _go_count(line: str, line_number: int) -> int | None:
    """Recognize a GO line, optionally followed by count and comments."""
    pos = 0
    while True:
        while pos < len(line) and line[pos] in ' \t':
            pos += 1
        if not line.startswith('/*', pos):
            break
        depth = 1
        pos += 2
        while pos < len(line) and depth:
            if line.startswith('/*', pos):
                depth += 1
                pos += 2
            elif line.startswith('*/', pos):
                depth -= 1
                pos += 2
            else:
                pos += 1
        if depth:
            return None
    match = _GO.match(line[pos:])
    if not match:
        return None
    tail = line[pos + match.end():].strip(' \t\r\n')
    count = 1
    number = _COUNT.match(tail)
    if number:
        digits = number.group()
        if len(digits.lstrip('0')) > len(str(MAX_REPEAT)):
            raise BatchSyntaxError(f'line {line_number}: GO count exceeds {MAX_REPEAT}')
        count = int(digits.lstrip('0') or '0')
        tail = tail[number.end():].lstrip(' \t')
        if not 1 <= count <= MAX_REPEAT:
            raise BatchSyntaxError(f'line {line_number}: GO count must be 1..{MAX_REPEAT}')
    elif tail and not tail.startswith(('--', '/*', ';', '+', '-')):
        return None
    state, _, has_sql = _scan(tail, 'normal', 0)
    if state != 'normal' or has_sql:
        raise BatchSyntaxError(f'line {line_number}: invalid GO suffix (or unclosed comment)')
    return count


def split_mssql_batches(sql: str) -> list[str]:
    """Split on standalone GO lines, preserving SQL text and repeat counts.

    GO counts must be positive and at most MAX_REPEAT. Delimiter lines may
    contain closed block comments or line comments. A block comment crossing
    a GO delimiter line is not supported. SQLCMD directives are not expanded.
    """
    if sql.startswith('\ufeff'):
        sql = sql[1:]
    batches: list[str] = []
    lines: list[str] = []
    state, depth, has_sql = 'normal', 0, False
    for line_number, line in enumerate(re.findall(r'[^\r\n]*(?:\r\n|\r|\n|$)', sql), 1):
        if not line:
            continue
        count = _go_count(line, line_number) if state == 'normal' else None
        if count is not None:
            if has_sql:
                batches.extend([''.join(lines)] * count)
            lines, has_sql = [], False
            continue
        state, depth, contains_sql = _scan(line, state, depth)
        has_sql |= contains_sql
        lines.append(line)
    if state != 'normal':
        raise BatchSyntaxError(f'unterminated SQL lexical construct: {state}')
    if has_sql:
        batches.append(''.join(lines))
    return batches


class MSSQLSQLEditorDialectBackend(PyMSSQLBackend):
    """Opt-in SQL Server backend for editor-style GO-delimited scripts."""

    def prepare_statements(self, statements: list[str]) -> list[str]:
        """Split original source into batches, never reconstruct split SQL."""
        try:
            if isinstance(statements, SQLStatements):
                return split_mssql_batches(statements.source)
            return [
                batch
                for statement in statements
                for batch in split_mssql_batches(statement)
            ]
        except BatchSyntaxError as exc:
            raise BadMigration(str(exc)) from exc

    def execute_statement(self, sql: str) -> None:
        """Execute one batch and consume all results to detect late errors."""
        cursor = self.cursor()
        try:
            cursor.execute(sql)
            while cursor.nextset():
                pass
        finally:
            cursor.close()
