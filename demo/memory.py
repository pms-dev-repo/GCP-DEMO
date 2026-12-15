"""Small repository port for the unmodified production workflows."""
from copy import deepcopy
from datetime import datetime, timezone
from threading import RLock
from types import SimpleNamespace
from uuid import uuid4
from weakref import WeakValueDictionary
import re

import streamlit as st

from demo.fixtures import HOTEL, planner_snapshot, seed


registration_sessions = WeakValueDictionary()


def session_store():
    token = st.query_params.get("registration_token")
    if token and (owner := registration_sessions.get(token)) is not None:
        return RegistrationSession(owner, token)
    if "_demo_repository" not in st.session_state:
        st.session_state["_demo_repository"] = Repository()
    return st.session_state["_demo_repository"]


class RegistrationSession:
    def __init__(self, owner, token):
        self.owner = owner
        self.token = token
        self.storage = self

    def table(self, name):
        if name != "registration_cards":
            raise PermissionError("Only the selected demo registration card is available.")
        return self.owner.table(name).eq("token", self.token)

    def from_(self, name):
        if name != "registration-card-documents":
            raise PermissionError("Only demo registration documents are available.")
        return self.owner.from_(name)


class Repository:
    def __init__(self):
        self.rows = seed()
        self.lock = RLock()
        self.objects = {}
        self.outbox = []
        self.storage = self

    def table(self, name):
        return Query(self.rows.setdefault(name, []), self.lock, self if name == "registration_cards" else None)

    def from_(self, name):
        return Bucket(self.objects.setdefault(name, {}))

    def rpc(self, name, arguments):
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=self._execute_rpc(name, arguments)))

    def _execute_rpc(self, name, arguments):
        if name == "daily_planner_history_dates" and arguments["p_client_code"] == HOTEL:
            from datetime import date, timedelta
            return [{"business_date": (date.today() - timedelta(days=offset)).isoformat()} for offset in range(3)]
        if name == "daily_planner_history" and arguments["p_client_code"] == HOTEL:
            return planner_snapshot(arguments["p_business_date"])
        attempts = self.rows.setdefault("gf_delivery_attempts", [])
        if name == "gf_claim_delivery":
            attempt = deepcopy(arguments["p"])
            if any(row["id"] == attempt["id"] for row in attempts):
                return False
            attempt["created_at"] = datetime.now(timezone.utc).isoformat()
            attempt["gf_delivery_events"] = []
            attempts.append(attempt)
            return True
        if name == "gf_record_delivery":
            attempt = next(row for row in attempts if row["id"] == arguments["p_id"])
            attempt["gf_delivery_events"].append({"event": arguments["p_event"],
                                                 "result": arguments["p_result"],
                                                 "created_at": datetime.now(timezone.utc).isoformat()})
            return True
        raise ValueError(f"Unsupported demo operation: {name}")


class Bucket:
    def __init__(self, objects):
        self.objects = objects

    def upload(self, path, content, file_options=None):
        self.objects[path] = bytes(content)

    def download(self, path):
        return self.objects[path]

    def remove(self, paths):
        for path in paths:
            self.objects.pop(path, None)

    def create_signed_url(self, path, seconds):
        from base64 import b64encode
        data = b64encode(self.objects[path]).decode("ascii")
        return {"signedURL": f"data:application/pdf;base64,{data}"}


def value(row, field):
    outer, _, inner = field.partition("->>")
    return (row.get(outer) or {}).get(inner) if inner else row.get(outer)


def matches_pattern(value_, pattern, *, ignore_case=False):
    expression = ".*".join(re.escape(part) for part in pattern.split("%"))
    return re.fullmatch(expression, str(value_ or ""), re.IGNORECASE if ignore_case else 0) is not None


class Query:
    def __init__(self, rows, lock, registration_owner=None):
        self.rows = rows
        self.lock = lock
        self.registration_owner = registration_owner
        self.predicates = []
        self.sorts = []
        self.start = 0
        self.end = None
        self.columns = "*"
        self.single_row = False
        self.operation = "select"
        self.payload = None
        self.conflict = ()

    def select(self, columns="*", **kwargs):
        self.columns = columns
        return self

    def insert(self, payload):
        self.operation, self.payload = "insert", payload
        return self

    def upsert(self, payload, on_conflict="id", **kwargs):
        self.operation, self.payload = "upsert", payload
        self.conflict = tuple(on_conflict.split(","))
        return self

    def update(self, payload):
        self.operation, self.payload = "update", payload
        return self

    def delete(self):
        self.operation = "delete"
        return self

    def filter(self, field, operator, target):
        operators = {
            "eq": lambda actual: actual == target,
            "neq": lambda actual: actual != target,
            "in": lambda actual: actual in target,
            "is": lambda actual: actual is None if target == "null" else actual == target,
            "like": lambda actual: matches_pattern(actual, target),
            "ilike": lambda actual: matches_pattern(actual, target, ignore_case=True),
            "gte": lambda actual: actual is not None and actual >= target,
            "lte": lambda actual: actual is not None and actual <= target,
            "gt": lambda actual: actual is not None and actual > target,
            "lt": lambda actual: actual is not None and actual < target,
        }
        self.predicates.append(lambda row: operators[operator](value(row, field)))
        return self

    def eq(self, field, target):
        return self.filter(field, "eq", target)

    def neq(self, field, target):
        return self.filter(field, "neq", target)

    def in_(self, field, target):
        return self.filter(field, "in", target)

    def is_(self, field, target):
        return self.filter(field, "is", target)

    def like(self, field, target):
        return self.filter(field, "like", target)

    def ilike(self, field, target):
        return self.filter(field, "ilike", target)

    def gte(self, field, target):
        return self.filter(field, "gte", target)

    def lte(self, field, target):
        return self.filter(field, "lte", target)

    def gt(self, field, target):
        return self.filter(field, "gt", target)

    def lt(self, field, target):
        return self.filter(field, "lt", target)

    def or_(self, expressions):
        options = [part.split(".", 2) for part in expressions.split(",")]
        self.predicates.append(lambda row: any(
            matches_pattern(value(row, field), term, ignore_case=True) if operator == "ilike" else str(value(row, field)) == term
            for field, operator, term in options
        ))
        return self

    def order(self, field, desc=False, **kwargs):
        self.sorts.append((field, desc))
        return self

    def range(self, start, end):
        self.start, self.end = start, end + 1
        return self

    def limit(self, count):
        self.end = self.start + count
        return self

    def maybe_single(self):
        self.single_row = True
        return self

    single = maybe_single

    def execute(self):
        with self.lock:
            return self._execute()

    def _execute(self):
        selected = [row for row in self.rows if all(check(row) for check in self.predicates)]
        if self.operation in {"insert", "upsert"}:
            entries = self.payload if isinstance(self.payload, list) else [self.payload]
            selected = []
            for payload in entries:
                existing = next((row for row in self.rows if self.conflict and
                    all(row.get(key) == payload.get(key) for key in self.conflict)), None)
                if existing is None:
                    existing = {
                        "id": str(uuid4()), "created_at": datetime.now(timezone.utc).isoformat(),
                        "version": 1,
                    }
                    self.rows.append(existing)
                existing.update(deepcopy(payload))
                if self.registration_owner is not None and existing.get("token"):
                    registration_sessions[existing["token"]] = self.registration_owner
                selected.append(existing)
        elif self.operation == "update":
            for row in selected:
                row.update(deepcopy(self.payload))
        elif self.operation == "delete":
            for row in selected:
                self.rows.remove(row)

        for field, descending in reversed(self.sorts):
            selected.sort(key=lambda row: (value(row, field) is not None, value(row, field)), reverse=descending)
        count = len(selected)
        selected = selected[self.start:self.end]
        if self.columns == "*,gf_delivery_events(*)":
            pass  # Events are embedded in each rehearsal attempt.
        elif self.columns != "*":
            columns = [part.strip().split(":", 1) for part in self.columns.split(",")]
            selected = [{part[0]: value(row, part[-1]) for part in columns} for row in selected]
        data = deepcopy(selected[0] if self.single_row and selected else None if self.single_row else selected)
        return SimpleNamespace(data=data, count=count)
