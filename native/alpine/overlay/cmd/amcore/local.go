// Native local ALAC queue for the Alpine build. Uses the upstream decoder
// and PCM queue, with no account state, remote URLs or media extraction.
package main

import (
	"bufio"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"time"

	"github.com/Eyevinn/mp4ff/mp4"
	"github.com/InkCitrus/apple-music-native-core/audio"
	"github.com/InkCitrus/apple-music-native-core/codec"
)

var badTrack = errors.New("expected an unprotected ALAC file")

type source struct {
	file   *os.File
	size   uint64
	track  *mp4.TrakBox
	dec    *codec.Decoder
	sample uint32
}

func (s *source) close() {
	if s.dec != nil {
		s.dec.Close()
	}
	s.file.Close()
}
func cookie(entry []byte) ([]byte, error) {
	for pos := 28; pos+8 <= len(entry); {
		size := int(binary.BigEndian.Uint32(entry[pos:]))
		if size < 8 || size > len(entry)-pos {
			return nil, badTrack
		}
		if string(entry[pos+4:pos+8]) == "alac" && size >= 36 {
			return entry[pos+12 : pos+36], nil
		}
		pos += size
	}
	return nil, badTrack
}
func openTrack(path string) (*source, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, badTrack
	}
	s := &source{file: f}
	ok := false
	defer func() {
		if !ok {
			s.close()
		}
	}()
	st, err := f.Stat()
	if err != nil || !st.Mode().IsRegular() {
		return nil, badTrack
	}
	s.size = uint64(st.Size())
	media, err := mp4.DecodeFile(f, mp4.WithDecodeMode(mp4.DecModeLazyMdat))
	if err != nil || media.Moov == nil || media.IsFragmented() {
		return nil, badTrack
	}
	for _, t := range media.Moov.Traks {
		if t == nil || t.Mdia == nil || t.Mdia.Minf == nil {
			continue
		}
		table := t.Mdia.Minf.Stbl
		if table == nil || table.Stsd == nil || len(table.Stsd.Children) != 1 ||
			table.Stsz == nil || table.Stsc == nil || (table.Stco == nil && table.Co64 == nil) || t.GetNrSamples() == 0 {
			continue
		}
		box, valid := table.Stsd.Children[0].(*mp4.UnknownBox)
		if !valid || box.Type() != "alac" {
			continue
		}
		config, e := cookie(box.Payload())
		if e != nil {
			return nil, e
		}
		s.dec, e = codec.New(config)
		if e != nil {
			return nil, badTrack
		}
		s.track = t
		ok = true
		return s, nil
	}
	return nil, badTrack
}
func (s *source) read() ([]byte, error) {
	if s.sample >= s.track.GetNrSamples() {
		return nil, io.EOF
	}
	s.sample++
	rs, err := s.track.GetRangesForSampleInterval(s.sample, s.sample)
	if err != nil || len(rs) != 1 {
		return nil, badTrack
	}
	r := rs[0]
	if r.Size == 0 || r.Size > 4<<20 || r.Offset > s.size || r.Size > s.size-r.Offset {
		return nil, badTrack
	}
	bytes := make([]byte, r.Size)
	if _, err = s.file.ReadAt(bytes, int64(r.Offset)); err != nil {
		return nil, badTrack
	}
	return s.dec.Decode(bytes)
}

type control struct {
	action string
	at     time.Time
}
type queue struct {
	sink      *audio.Sink
	format    codec.Format
	written   uint64
	underruns uint64
}

func (q *queue) reset(abort bool) {
	if q.sink == nil {
		return
	}
	q.underruns += q.sink.Stats().Underruns
	if abort {
		q.sink.Abort()
	}
	q.sink.Close()
	q.sink = nil
	q.written = 0
}
func (q *queue) output(f codec.Format) error {
	if q.sink != nil && (q.format.SampleRate != f.SampleRate || q.format.Channels != f.Channels || q.format.Bits != f.Bits) {
		q.reset(false)
	}
	if q.sink == nil {
		sink, err := audio.New(f.SampleRate, f.Channels, f.Bits, 0.01)
		if err != nil {
			return err
		}
		q.sink = sink
		if v := sink.CurrentVolume(); !(v >= 0 && v <= .01001) {
			return errors.New("volume not confirmed")
		}
	}
	q.format = f
	return nil
}
func localQueue(paths []string) error {
	if len(paths) == 0 {
		return badTrack
	}
	stdin := make(chan control, 1)
	go func() {
		lines := bufio.NewScanner(os.Stdin)
		for lines.Scan() {
			switch lines.Text() {
			case "next", "stop":
				stdin <- control{lines.Text(), time.Now()}
			}
		}
	}()
	log := json.NewEncoder(os.Stdout)
	var q queue
	defer q.reset(true)
	start := time.Now()
	begin := start
	reason := "cold"
	for i := 0; i < len(paths); i++ {
		s, e := openTrack(paths[i])
		if e != nil {
			return e
		}
		cmd, err := q.play(s, i+1, i == len(paths)-1, start, begin, reason, stdin, log)
		s.close()
		if err != nil {
			return err
		}
		if cmd.action != "" {
			q.reset(true)
			if cmd.action == "stop" {
				break
			}
			reason = "next"
			begin = cmd.at
		} else {
			reason = "continuous"
			begin = time.Now()
		}
	}
	q.reset(false)
	return log.Encode(map[string]any{"event": "done", "underruns": q.underruns})
}

func (q *queue) play(s *source, index int, last bool, start, begin time.Time, reason string, commands <-chan control, log *json.Encoder) (control, error) {
	f := s.dec.Format()
	if err := q.output(f); err != nil {
		return control{}, err
	}
	rate := float64(f.SampleRate)
	boundary := q.written
	var played, eof bool
	progress := time.Now()
	var position float64
	for {
		select {
		case cmd := <-commands:
			return cmd, nil
		default:
		}
		pos := q.sink.Position()
		if pos > position {
			position = pos
			progress = time.Now()
		}
		if time.Since(progress) > 4*time.Second {
			return control{}, fmt.Errorf("output clock stopped")
		}
		if !played && pos*rate > float64(boundary)+0.5 {
			played = true
			if err := log.Encode(map[string]any{"event": "playing", "index": index, "reason": reason,
				"elapsedUs": time.Since(start).Microseconds(), "waitUs": time.Since(begin).Microseconds(),
				"rate": f.SampleRate, "bits": f.Bits, "deviceRate": audio.HardwareRate(),
				"consumed": uint64(pos*rate+.5) - boundary}); err != nil {
				return control{}, err
			}
		}
		backlog := q.sink.Stats().QueuedFrames
		if eof && played && (!last || backlog == 0) {
			return control{}, nil
		}
		if eof || backlog > uint64(f.SampleRate)/3 {
			time.Sleep(time.Millisecond)
			continue
		}
		block, err := s.read()
		if err == io.EOF {
			if q.written == boundary {
				return control{}, badTrack
			}
			eof = true
			if last || (!played && q.written < uint64(f.SampleRate)/4) {
				if err = q.sink.Start(); err != nil {
					return control{}, err
				}
			}
			continue
		}
		if err != nil {
			return control{}, err
		}
		if err = q.sink.Write(block); err != nil {
			return control{}, err
		}
		q.written += uint64(len(block)) / (uint64(f.Channels) * uint64(f.Bits/8))
	}
}
