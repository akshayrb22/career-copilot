"""`LeadSink` over the person's existing Notion tracker (spec 022).

Unlike `notion_applications.py`, this adapter owns nothing in Notion: it is handed the id
of a database the person built, reads four of its columns and adds rows with five. It
never creates a database or a column, never edits or archives a row, and sends only the
property names below, so a renamed column fails loudly instead of writing elsewhere.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Sequence
from typing import Any

import httpx

from career_copilot.adapters.sources.notion import (
    API_ROOT,
    KEY_ENV,
    NOTION_VERSION,
    PAGE_SIZE,
    TIMEOUT,
    NotionError,
    _explain,
)
from career_copilot.domain.leads import Lead, TrackerRow, body_sections

COMPANY = "Company"
POSITION = "Position"
STAGE = "Stage"
FIT = "Fit"
POSTING_URL = "Posting URL"
LEAD_STAGE = "Lead"
TEXT_LIMIT = 1900  # Notion caps one rich-text object at 2000 characters.


class NotionLeadSink:
    def __init__(
        self,
        database_id: str,
        api_key: str | None = None,
        client: httpx.Client | None = None,
        api_root: str = API_ROOT,
    ) -> None:
        self.database_id = database_id.replace("-", "")
        self.api_key = api_key or os.environ.get(KEY_ENV, "")
        self._client = client or httpx.Client()
        self._api_root = api_root

    def existing(self) -> Sequence[TrackerRow]:
        if not self.api_key:
            raise NotionError(f"{KEY_ENV} is not set in .env")
        return [_row(page) for page in self._pages()]

    def add(self, lead: Lead) -> str:
        if not self.api_key:
            raise NotionError(f"{KEY_ENV} is not set in .env")
        payload = self._send(
            "POST",
            "/pages",
            {
                "parent": {"database_id": self.database_id},
                "properties": properties(lead),
                "children": blocks(lead),
            },
        )
        return str(payload.get("url") or payload.get("id") or "")

    def _pages(self) -> Iterator[dict[str, Any]]:
        cursor: str | None = None
        while True:
            body: dict[str, Any] = {"page_size": PAGE_SIZE}
            if cursor:
                body["start_cursor"] = cursor
            payload = self._send("POST", f"/databases/{self.database_id}/query", body)
            for page in payload.get("results") or []:
                if isinstance(page, dict):
                    yield page
            cursor = payload.get("next_cursor")
            if not payload.get("has_more") or not cursor:
                return

    def _send(self, method: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.request(
                method,
                f"{self._api_root}{path}",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Notion-Version": NOTION_VERSION,
                },
                json=body,
                timeout=TIMEOUT,
            )
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            raise NotionError(_explain(exc)) from None
        except httpx.HTTPError as exc:
            raise NotionError(f"Notion unreachable ({type(exc).__name__})") from None
        except ValueError:
            raise NotionError("Notion returned a response that was not JSON") from None
        if not isinstance(payload, dict):
            raise NotionError("Notion returned a response that was not an object")
        return payload


def properties(lead: Lead) -> dict[str, Any]:
    """Exactly the five tracker columns a lead fills. Nothing else is ever sent."""
    return {
        COMPANY: {"title": _text(lead.company)},
        POSITION: {"multi_select": [{"name": p} for p in lead.positions]},
        STAGE: {"select": {"name": LEAD_STAGE}},
        FIT: {"number": lead.fit},
        POSTING_URL: {"url": lead.url or None},
    }


def blocks(lead: Lead) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for heading, lines in body_sections(lead):
        out.append(
            {"object": "block", "type": "heading_3", "heading_3": {"rich_text": _text(heading)}}
        )
        out.extend(
            {
                "object": "block",
                "type": "bulleted_list_item",
                "bulleted_list_item": {"rich_text": _text(line)},
            }
            for line in lines
        )
    return out


def _text(value: str) -> list[dict[str, Any]]:
    cut = value if len(value) <= TEXT_LIMIT else value[: TEXT_LIMIT - 1] + "…"
    return [{"type": "text", "text": {"content": cut}}]


def _row(page: dict[str, Any]) -> TrackerRow:
    props = page.get("properties")
    props = props if isinstance(props, dict) else {}
    return TrackerRow(
        company=_plain(props.get(COMPANY), "title"),
        positions=tuple(
            str(option.get("name", ""))
            for option in (_prop(props.get(POSITION), "multi_select") or [])
            if isinstance(option, dict)
        ),
        url=str(_prop(props.get(POSTING_URL), "url") or ""),
        stage=str((_prop(props.get(STAGE), "select") or {}).get("name", "")),
    )


def _prop(prop: Any, kind: str) -> Any:
    return prop.get(kind) if isinstance(prop, dict) else None


def _plain(prop: Any, kind: str) -> str:
    parts = _prop(prop, kind) or []
    return "".join(str(p.get("plain_text", "")) for p in parts if isinstance(p, dict))
