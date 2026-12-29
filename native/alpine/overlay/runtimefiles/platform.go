package runtimefiles

import (
	"debug/elf"
	"errors"
	"os"
)

// A supported host can run the daemon even when a matching subscription
// runtime is not distributed. Never infer the runtime from CPU alone.
func hostPlatform(system, arch string) (string, error) {
	key := system + "-" + arch
	switch key {
	case "darwin-arm64", "linux-amd64", "windows-amd64", "linux-arm64":
		return key, nil
	}
	return "", errors.New("unsupported")
}

func manifestName(key string) string {
	switch key {
	case "darwin-arm64":
		return "locks/arm64.json"
	case "linux-amd64", "windows-amd64":
		return "locks/x64.json"
	default:
		return "locks/" + key + ".json"
	}
}

func ManifestPresent(key string) bool {
	_, err := locks.ReadFile(manifestName(key))
	return err == nil
}

// Inspect only the host executable. Never run it during diagnostics.
func HelperStatus(key, path string) string {
	st, err := os.Stat(path)
	if os.IsNotExist(err) {
		return "missing"
	}
	if err != nil || !st.Mode().IsRegular() {
		return "invalid"
	}
	if key != "linux-arm64" {
		return "present"
	}
	if st.Mode().Perm()&0111 == 0 {
		return "notExecutable"
	}
	f, err := elf.Open(path)
	if err != nil {
		return "invalid"
	}
	defer f.Close()
	if f.Class != elf.ELFCLASS64 || f.Machine != elf.EM_AARCH64 || f.Data != elf.ELFDATA2LSB ||
		(f.Type != elf.ET_EXEC && f.Type != elf.ET_DYN) || f.Entry == 0 {
		return "incompatible"
	}
	return "present"
}
