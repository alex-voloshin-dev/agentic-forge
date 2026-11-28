"""Tests for the taskstore fixture library (run inside the spine E2E copy, not the plugin suite)."""

from __future__ import annotations

import pytest

from taskstore import TaskStore


def test_add_returns_incrementing_ids() -> None:
    store = TaskStore()
    assert store.add("first") == 1
    assert store.add("second") == 2


def test_add_rejects_empty_title() -> None:
    store = TaskStore()
    with pytest.raises(ValueError):
        store.add("   ")


def test_list_open_by_default_and_with_done() -> None:
    store = TaskStore()
    a = store.add("a")
    store.add("b")
    store.complete(a)
    assert [t.title for t in store.list()] == ["b"]
    assert {t.title for t in store.list(include_done=True)} == {"a", "b"}


def test_complete_unknown_raises() -> None:
    store = TaskStore()
    with pytest.raises(KeyError):
        store.complete(999)


def test_add_defaults_to_normal_priority() -> None:
    store = TaskStore()
    store.add("a")
    assert store.list()[0].priority == "normal"


@pytest.mark.parametrize("priority", ["low", "normal", "high"])
def test_add_accepts_each_priority(priority: str) -> None:
    store = TaskStore()
    store.add("a", priority=priority)
    assert store.list()[0].priority == priority


@pytest.mark.parametrize("priority", ["urgent", "", "HIGH"])
def test_add_rejects_an_unknown_priority(priority: str) -> None:
    store = TaskStore()
    with pytest.raises(ValueError):
        store.add("a", priority=priority)
    assert store.list() == []


def test_list_orders_by_priority_and_keeps_insertion_order_within_one() -> None:
    store = TaskStore()
    store.add("low one", priority="low")
    store.add("normal one")
    store.add("high one", priority="high")
    store.add("normal two")
    assert [t.title for t in store.list()] == ["high one", "normal one", "normal two", "low one"]


def test_list_keeps_the_include_done_filter() -> None:
    store = TaskStore()
    a = store.add("high", priority="high")
    store.add("low", priority="low")
    store.complete(a)
    assert [t.title for t in store.list()] == ["low"]
    assert [t.title for t in store.list(include_done=True)] == ["high", "low"]
