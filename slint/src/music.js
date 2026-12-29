// Executed only after the user chooses the macOS Music connector.
// Track and playlist objects stay inside the Music process.
function run(argv) {
    const music = Application('Music')
    const [op, arg] = argv
    const tracks = () => music.libraryPlaylists[0].tracks
    const state = {}
    if (op === 'music') {
        const all = tracks()
        const ids = all.persistentID(), names = all.name(), artists = all.artist()
        const albums = all.album(), durations = all.duration()
        if (ids.length !== names.length || ids.length !== durations.length || ids.length !== albums.length || ids.length !== artists.length) return JSON.stringify({error:true})
        state.rows = ids.map((id,i)=>[names[i],artists[i],albums[i],durations[i],id])
        state.mode = 'music'
    } else if (op === 'play') {
        if (!/^[0-9A-F]{16}$/i.test(arg)) return JSON.stringify({error:true})
        const pick = tracks().whose({persistentID:arg})[0]
        if (pick.persistentID() !== arg) return JSON.stringify({error:true})
        music.play(pick)
    } else if (op === 'next') music.nextTrack()
    else if (op === 'previous') music.previousTrack()
    else if (op === 'toggle') music.playpause()
    else if (op === 'shuffle') music.shuffleEnabled = !music.shuffleEnabled()
    else if (op === 'repeat') music.songRepeat = ({off:'all',all:'one',one:'off'})[music.songRepeat()] || 'off'
    else if (op === 'volume') music.soundVolume = Math.round(100*Number(arg))
    else if (op === 'seek') {
        const [id, fraction] = arg.split(':')
        if (music.currentTrack.persistentID() !== id) return JSON.stringify({error:true})
        music.playerPosition = music.currentTrack.duration() * Number(fraction)
    }
    state.shuffle = music.shuffleEnabled()
    state.repeat = ['off','all','one'].indexOf(music.songRepeat())
    state.playing = music.playerState() === 'playing'
    state.volume = music.soundVolume()/100
    try {
        state.id = music.currentTrack.persistentID()
        state.elapsed = music.playerPosition()
    } catch (_) {}
    return JSON.stringify(state)
}
