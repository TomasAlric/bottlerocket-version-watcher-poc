"""Installation-bound orchestration records on the existing state branch."""
from watcher.__main__ import CERTIFICATION_FILE, git, read_document, read_state, update_document


class State:
    def __init__(self, directory, remote, ref, token, instance):
        self.directory = directory
        self.ref = ref
        self.token = token
        self.instance = instance
        git("init", "--quiet", directory=directory)
        git("remote", "add", "origin", remote, directory=directory)

    def snapshot(self):
        head, catalog = read_state(self.directory, ref=self.ref, token=self.token)
        state = read_document(self.directory, head, CERTIFICATION_FILE, None)
        if state is not None and (state.get("schema_version") != 1 or state.get("instance") != self.instance):
            raise ValueError("Certification state belongs to a different installation or schema")
        return head, catalog, state

    def initialize(self):
        def read():
            head, catalog, state = self.snapshot()
            return head, {"state": state, "requests": sorted(catalog["requests"]), "catalog_sha": head}

        def initialize(previous):
            if previous["state"] is not None:
                return previous
            return {
                "schema_version": 1, "instance": self.instance,
                "baseline_catalog_sha": previous["catalog_sha"], "baseline": previous["requests"],
                "campaigns": {}, "notifications": {},
            }

        return update_document(self.directory, CERTIFICATION_FILE, read, initialize,
                               write=True, token=self.token, ref=self.ref)[2]

    def mutate(self, change):
        def read():
            head, _, state = self.snapshot()
            if state is None:
                raise ValueError("Initialize certification state before starting campaigns")
            return head, state

        return update_document(self.directory, CERTIFICATION_FILE, read,
                               change,
                               write=True, token=self.token, ref=self.ref)[1]
