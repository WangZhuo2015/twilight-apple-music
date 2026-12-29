package main

import (
	"bytes"
	"encoding/binary"
	"errors"
	"io"
	"os"
	"path/filepath"
	"testing"
)

func TestReadALAC(t *testing.T) {
	for _, name := range []string{"pcm-16-44100", "pcm-24-96000", "pcm-24-192000"} {
		t.Run(name, func(t *testing.T) {
			base := filepath.Join("testdata", name)
			input, err := openTrack(base + ".m4a")
			if err != nil {
				t.Fatal(err)
			}
			defer input.close()
			reference, err := os.Open(base + ".pcm")
			if err != nil {
				t.Fatal(err)
			}
			defer reference.Close()
			count := 0
			for {
				pcm, err := input.read()
				if errors.Is(err, io.EOF) {
					break
				}
				if err != nil {
					t.Fatal(err)
				}
				want := make([]byte, len(pcm))
				if _, err = io.ReadFull(reference, want); err != nil || !bytes.Equal(pcm, want) {
					t.Fatal("PCM mismatch")
				}
				count += len(pcm)
			}
			if n, err := reference.Read(make([]byte, 1)); n != 0 || err != io.EOF || count == 0 {
				t.Fatal("incorrect output length")
			}
		})
	}
}
func TestInvalidALACEntry(t *testing.T) {
	entry := make([]byte, 64)
	copy(entry[32:], "alac")
	for _, n := range []uint32{0, 4, 8, 35, 37, 0xffffffff} {
		binary.BigEndian.PutUint32(entry[28:], n)
		if _, err := cookie(entry); err == nil {
			t.Fatal("invalid size accepted", n)
		}
	}
	binary.BigEndian.PutUint32(entry[28:], 36)
	if c, err := cookie(entry); err != nil || len(c) != 24 {
		t.Fatal("valid size rejected")
	}
	copy(entry[32:], "enca")
	if _, err := cookie(entry); err == nil {
		t.Fatal("non-ALAC entry accepted")
	}
}
