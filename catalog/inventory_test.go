package catalog

import (
	"encoding/json"
	"os"
	"testing"
)

func TestInventoryContainsOnlyCustomPluginsWithExplicitPrerequisites(t *testing.T) {
	data, err := os.ReadFile("../plugins.json")
	if err != nil {
		t.Fatal(err)
	}
	var inventory struct {
		SchemaVersion int `json:"schema_version"`
		Plugins       []struct {
			ID           string   `json:"plugin_id"`
			Repository   string   `json:"repository_url"`
			Version      string   `json:"source_version"`
			SDK          string   `json:"sdk_version"`
			InstallMode  string   `json:"installation_mode"`
			Status       string   `json:"status"`
			Requirements []string `json:"requirements"`
		} `json:"plugins"`
	}
	if err := json.Unmarshal(data, &inventory); err != nil {
		t.Fatal(err)
	}
	if inventory.SchemaVersion != 1 || len(inventory.Plugins) != 9 {
		t.Fatal("expected nine custom inventory entries with schema version 1")
	}
	expected := map[string]struct{ repo, version, sdk, mode, status string }{
		"bloem.storage.bookwarehouse":  {"bloem-plugin-bookwarehouse", "0.5.4", "0.30.1", "native", "requires_native_approval"},
		"bloem.storage.s3":             {"bloem-storage-s3", "0.4.7", "0.30.1", "native", "requires_native_approval"},
		"bloem.storage.infinidysk":     {"bloem-storage-infinidysk", "0.1.8", "0.30.1", "native", "requires_native_approval"},
		"bloem.requests.bookwarehouse": {"bloem-plugin-requests-bookwarehouse", "0.1.7", "0.30.1", "ordinary", "requires_connection_and_policy"},
		"bloem.requests.audiobooks":    {"bloem-plugin-requests-audiobooks", "0.1.6", "0.30.1", "ordinary", "requires_connection_and_download_client"},
		"bloem.pastime":                {"bloem-plugin-pastime", "0.5.2", "0.30.1", "ordinary", "requires_connection_and_policy"},
		"bloem.watchprovider.trakt":    {"bloem-plugin-watchprovider-trakt", "0.3.5", "0.30.1", "ordinary", "requires_trakt_app"},
		"bloem.requests.arr":           {"bloem-plugin-requests-arr", "0.2.2", "0.30.1", "ordinary", "requires_connection"},
		"bloem.requests.switchyard":    {"bloem-plugin-requests-switchyard", "0.1.1", "0.30.0", "ordinary", "requires_connection"},
	}
	for _, p := range inventory.Plugins {
		want, ok := expected[p.ID]
		if !ok {
			t.Fatalf("unexpected or duplicate plugin %q", p.ID)
		}
		delete(expected, p.ID)
		if p.Repository != "https://github.com/Bloem-Studios/"+want.repo || p.Version != want.version || p.SDK != want.sdk || p.InstallMode != want.mode || p.Status != want.status || len(p.Requirements) == 0 {
			t.Errorf("invalid identity/version/install prerequisites for %s", p.ID)
		}
	}
	if len(expected) != 0 {
		t.Fatal("missing custom plugin")
	}
}
