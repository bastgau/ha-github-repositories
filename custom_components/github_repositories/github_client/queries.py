"""GraphQL documents of the GitHub client and the builder of the manifest query."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

VIEWER_QUERY = """
query Viewer {
  viewer { id databaseId login url }
}
"""

REPOSITORY_FIELDS = "id databaseId name nameWithOwner url isPrivate isArchived isFork isMirror isTemplate"

REPOSITORIES_QUERY = f"""
query Repositories($after: String) {{
  viewer {{
    repositories(
      first: 100
      after: $after
      ownerAffiliations: [OWNER]
      orderBy: {{ field: NAME, direction: ASC }}
    ) {{
      pageInfo {{ hasNextPage endCursor }}
      nodes {{ {REPOSITORY_FIELDS} }}
    }}
  }}
}}
"""

OVERVIEW_QUERY = f"""
query Overview($ids: [ID!]!, $withViewer: Boolean!) {{
  rateLimit {{ cost remaining resetAt }}
  viewer @include(if: $withViewer) {{
    id
    databaseId
    login
    url
    followers {{ totalCount }}
    following {{ totalCount }}
    repositories(privacy: PUBLIC, ownerAffiliations: [OWNER]) {{ totalCount }}
    privateRepositories: repositories(privacy: PRIVATE, ownerAffiliations: [OWNER]) {{ totalCount }}
  }}
  nodes(ids: $ids) {{
    __typename
    ... on Repository {{
      {REPOSITORY_FIELDS}
      defaultBranchRef {{
        name
        target {{ ... on Commit {{ messageHeadline oid url committedDate }} }}
      }}
      hasIssuesEnabled
      hasDiscussionsEnabled
      stargazerCount
      forkCount
      watchers {{ totalCount }}
      discussionsCount: discussions {{ totalCount }}
      latestDiscussion: discussions(first: 1, orderBy: {{ field: CREATED_AT, direction: DESC }}) {{
        nodes {{ title number url createdAt }}
      }}
      openIssues: issues(first: 1, states: OPEN, orderBy: {{ field: CREATED_AT, direction: DESC }}) {{
        totalCount
        nodes {{ title number url createdAt }}
      }}
      openPullRequests: pullRequests(first: 1, states: OPEN, orderBy: {{ field: CREATED_AT, direction: DESC }}) {{
        totalCount
        nodes {{ title number url createdAt }}
      }}
      # Labels of the open issues and pull requests (the 50 newest), to leave out those the user ignores.
      openIssueLabels: issues(first: 50, states: OPEN, orderBy: {{ field: CREATED_AT, direction: DESC }}) {{
        nodes {{ labels(first: 10) {{ nodes {{ name }} }} }}
      }}
      openPullRequestLabels: pullRequests(first: 50, states: OPEN, orderBy: {{ field: CREATED_AT, direction: DESC }}) {{
        nodes {{ labels(first: 10) {{ nodes {{ name }} }} }}
      }}
      # Latest activity: the most recently updated issue, pull request and discussion, open or closed. Their
      # updatedAt moves with a comment, a close or a merge.
      updatedIssue: issues(first: 1, orderBy: {{ field: UPDATED_AT, direction: DESC }}) {{ nodes {{ updatedAt url }} }}
      updatedPullRequest: pullRequests(first: 1, orderBy: {{ field: UPDATED_AT, direction: DESC }}) {{
        nodes {{ updatedAt url }}
      }}
      updatedDiscussion: discussions(first: 1, orderBy: {{ field: UPDATED_AT, direction: DESC }}) {{
        nodes {{ updatedAt url }}
      }}
      mergedPullRequests: pullRequests(states: MERGED) {{ totalCount }}
      latestRelease {{
        name
        tagName
        url
        publishedAt
        releaseAssets(first: 100) {{ nodes {{ downloadCount }} }}
      }}
      latestTag: refs(first: 1, refPrefix: "refs/tags/", orderBy: {{ field: TAG_COMMIT_DATE, direction: DESC }}) {{
        nodes {{
          name
          target {{
            ... on Commit {{ url committedDate }}
            ... on Tag {{ target {{ ... on Commit {{ url committedDate }} }} }}
          }}
        }}
      }}
    }}
  }}
}}
"""

# No public gists count here: GraphQL answers FORBIDDEN on viewer.gists to a fine-grained token, and since viewer
# is non-null the error nulled the whole overview answer (seen with a real token, December 2026). The client reads
# the count from the public REST profile instead.
# Apart from the overview: every release with its files is far more nodes, and has pages of its own.
RELEASES_QUERY = """
query Releases($ids: [ID!]!, $after: String) {
  rateLimit { cost remaining resetAt }
  nodes(ids: $ids) {
    ... on Repository {
      id
      releases(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { releaseAssets(first: 100) { nodes { downloadCount } } }
      }
    }
  }
}
"""

MANIFEST_DIRS_QUERY = """
query ManifestDirs($ids: [ID!]!) {
  nodes(ids: $ids) {
    ... on Repository {
      id
      customComponents: object(expression: "HEAD:custom_components") {
        ... on Tree { entries { name type } }
      }
    }
  }
}
"""


def build_manifests_query(requests: Sequence[tuple[str, Sequence[str]]]) -> tuple[str, dict[str, Any]]:
    """Build the query reading the ``manifest.json`` blobs of several repositories.

    Paths travel as variables, never interpolated into the document: a directory name cannot inject GraphQL.

    Args:
        requests (Sequence[tuple[str, Sequence[str]]]): Per repository, its node id and the directory names under ``custom_components/``.

    Returns:
        tuple[str, dict[str, Any]]: The document (alias ``r{i}`` per repository, ``m{j}`` per directory) and its
        variables.

    """
    declarations: list[str] = []
    selections: list[str] = []
    variables: dict[str, Any] = {}
    for index, (node_id, directories) in enumerate(requests):
        declarations.append(f"$id{index}: ID!")
        variables[f"id{index}"] = node_id
        objects: list[str] = []
        for position, directory in enumerate(directories):
            name = f"p{index}_{position}"
            declarations.append(f"${name}: String!")
            variables[name] = f"HEAD:custom_components/{directory}/manifest.json"
            objects.append(f"m{position}: object(expression: ${name}) {{ ... on Blob {{ text isTruncated }} }}")
        selections.append(f"r{index}: node(id: $id{index}) {{ ... on Repository {{ id {' '.join(objects)} }} }}")
    document = f"query Manifests({', '.join(declarations)}) {{ {' '.join(selections)} }}"
    return document, variables
