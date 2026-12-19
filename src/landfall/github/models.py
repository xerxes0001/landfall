from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class GitHubUser(BaseModel):
    login: str
    type: str | None = None
    id: int | None = None


class PullRequest(BaseModel):
    number: int
    title: str = ""
    user: GitHubUser | None = None
    author_association: str | None = None
    created_at: datetime
    merged_at: datetime
    html_url: str | None = None

    @classmethod
    def from_search_item(cls, item: dict) -> "PullRequest | None":
        merged_at = (item.get("pull_request") or {}).get("merged_at")
        if not merged_at:
            return None
        return cls.model_validate(
            {
                "number": item["number"],
                "title": item.get("title") or "",
                "user": item.get("user"),
                "author_association": item.get("author_association"),
                "created_at": item["created_at"],
                "merged_at": merged_at,
                "html_url": item.get("html_url"),
            }
        )


class RepoMeta(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    full_name: str
    stars: int = Field(alias="stargazers_count")
    default_branch: str = "main"
    archived: bool = False
    disabled: bool = False
    forks: int = Field(0, alias="forks_count")
    open_issues: int = Field(0, alias="open_issues_count")
    github_id: int | None = Field(None, alias="id")


class TreeEntry(BaseModel):
    path: str
    type: str
    sha: str
    size: int | None = None


class RepoTree(BaseModel):
    sha: str
    tree: list[TreeEntry]
    truncated: bool = False


class IssueSample(BaseModel):
    number: int
    title: str = ""
    assignees: list[str] = Field(default_factory=list)
    comments: int = 0
    body: str = ""

    @classmethod
    def from_rest(cls, raw: dict) -> "IssueSample":
        assignees: list[str] = []
        for raw_assignee in raw.get("assignees") or []:
            if isinstance(raw_assignee, dict):
                login = raw_assignee.get("login")
                if login:
                    assignees.append(str(login))
            elif isinstance(raw_assignee, str) and raw_assignee:
                assignees.append(raw_assignee)
        return cls(
            number=int(raw["number"]),
            title=str(raw.get("title") or ""),
            assignees=assignees,
            comments=int(raw.get("comments") or 0),
            body=str(raw.get("body") or ""),
        )


@dataclass
class SearchPage:
    total_count: int
    items: list[PullRequest]
    incomplete_results: bool = False
