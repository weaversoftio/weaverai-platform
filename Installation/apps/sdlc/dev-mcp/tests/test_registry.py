import respx

from devmcp.tools import registry

_HOST = "weaverai-registry.local"
_REPO = f"{_HOST}/apps/todo-app"


async def test_repos_list():
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"https://{_HOST}/v2/_catalog").respond(200, json={"repositories": ["apps/todo-app"]})
        result = await registry.registry_repos_list(_HOST)
    assert result == {"repositories": ["apps/todo-app"]}


async def test_tags_list():
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"https://{_HOST}/v2/apps/todo-app/tags/list").respond(
            200, json={"name": "apps/todo-app", "tags": ["v1", "v2"]}
        )
        result = await registry.registry_tags_list(_REPO)
    assert result == {"name": "apps/todo-app", "tags": ["v1", "v2"]}


async def test_tags_list_rejects_repository_without_host():
    try:
        await registry.registry_tags_list("no-slash-here")
    except RuntimeError as e:
        assert "repository must be" in str(e)
    else:
        raise AssertionError("expected RuntimeError")


async def test_manifest_inspect():
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"https://{_HOST}/v2/apps/todo-app/manifests/v2").respond(
            200,
            json={"schemaVersion": 2, "layers": []},
            headers={
                "Docker-Content-Digest": "sha256:abc123",
                "Content-Type": "application/vnd.oci.image.manifest.v1+json",
            },
        )
        result = await registry.registry_manifest_inspect(_REPO, "v2")
    assert result["digest"] == "sha256:abc123"
    assert result["media_type"] == "application/vnd.oci.image.manifest.v1+json"
    assert result["manifest"] == {"schemaVersion": 2, "layers": []}


async def test_tag_delete_resolves_digest_then_deletes():
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"https://{_HOST}/v2/apps/todo-app/manifests/v1").respond(
            200, json={"schemaVersion": 2}, headers={"Docker-Content-Digest": "sha256:deadbeef"}
        )
        router.delete(f"https://{_HOST}/v2/apps/todo-app/manifests/sha256:deadbeef").respond(202)
        result = await registry.registry_tag_delete(_REPO, "v1")
    assert result == {
        "repository": _REPO,
        "tag": "v1",
        "digest": "sha256:deadbeef",
        "deleted": True,
    }


async def test_tag_delete_raises_when_digest_header_missing():
    async with respx.mock(assert_all_called=True) as router:
        router.get(f"https://{_HOST}/v2/apps/todo-app/manifests/v1").respond(200, json={"schemaVersion": 2})
        try:
            await registry.registry_tag_delete(_REPO, "v1")
        except RuntimeError as e:
            assert "Docker-Content-Digest" in str(e)
        else:
            raise AssertionError("expected RuntimeError")
