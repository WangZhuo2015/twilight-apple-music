package runtimefiles

import (
	"context"
	"os"
	"path/filepath"
	"runtime"
	"testing"
)

func TestPlatformMatrix(t *testing.T) {
	for _, tc := range []struct{ system, arch, key string }{
		{"linux", "arm64", "linux-arm64"},
		{"darwin", "arm64", "darwin-arm64"},
		{"windows", "amd64", "windows-amd64"},
		{"linux", "amd64", "linux-amd64"},
		{"linux", "arm", ""},
		{"darwin", "amd64", ""},
	} {
		k, err := hostPlatform(tc.system, tc.arch)
		if k != tc.key || (err == nil) != (tc.key != "") {
			t.Errorf("%s/%s", tc.system, tc.arch)
		}
	}
}

func TestNoRuntimeFallback(t *testing.T) {
	if manifestName("linux-arm64") == manifestName("linux-amd64") ||
		manifestName("linux-arm64") == manifestName("darwin-arm64") {
		t.Fatal("different host targets must not share a runtime")
	}
	if !ManifestPresent("darwin-arm64") || !ManifestPresent("linux-amd64") {
		t.Fatal("existing platform missing")
	}
	if ManifestPresent("linux-arm64") {
		t.Fatal("review new upstream platform support before updating this pin")
	}
}

func TestHostExecutable(t *testing.T) {
	if runtime.GOOS != "linux" || runtime.GOARCH != "arm64" {
		t.Skip("run on target")
	}
	key, err := Platform()
	if err != nil || key != "linux-arm64" {
		t.Fatal(key, err)
	}
	exe, err := os.Executable()
	if err != nil || HelperStatus(key, exe) != "present" {
		t.Fatal("ARM64 executable not recognized")
	}
	root := t.TempDir()
	path := filepath.Join(root, HelperName())
	if HelperStatus(key, path) != "missing" {
		t.Fatal("unexpected component")
	}
	if err = os.WriteFile(path, []byte("not executable"), 0600); err != nil {
		t.Fatal(err)
	}
	if HelperStatus(key, path) != "notExecutable" {
		t.Fatal("missing permission check")
	}
	if err = os.Chmod(path, 0700); err != nil {
		t.Fatal(err)
	}
	if HelperStatus(key, path) != "invalid" {
		t.Fatal("unexpected executable format")
	}
}

func TestMissingBundle(t *testing.T) {
	if runtime.GOOS != "linux" || runtime.GOARCH != "arm64" {
		t.Skip("run on target")
	}
	root := t.TempDir()
	dest := filepath.Join(root, "data")
	err := Setup(context.Background(), dest, root)
	if err == nil || err.Error() != "setup" {
		t.Fatal("missing runtime must be a setup error", err)
	}
	if _, err := os.Stat(dest); !os.IsNotExist(err) {
		t.Fatal("unexpected partial installation")
	}
}
