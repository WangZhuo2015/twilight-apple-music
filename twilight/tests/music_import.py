"""Offline data boundary test for music."""
import plistlib
from local_music import open_local


def validate(tmp):
    data = tmp/'music.input'
    data.write_bytes(plistlib.dumps({'Tracks':{str(i):{'Name':'曲目 '+str(i),'Artist':'Test','Location':'private'}
                                             for i in range(28)}}))
    library = open_local(data)
    first = library.call('music.collection',dict(kind='songs'))
    assert first['more']==24 and 'private' not in str(first)
    last = library.call('music.collection',dict(kind='songs',offset=first['more']))
    assert not last['more'] and len(last['rows'])==4
    result = library.call('music.collection',dict(kind='find',term='曲目 27'))
    assert len(result['rows'])==1 and not result['rows'][0]['available']
    try:
        library.call('music.browse',{})
    except ValueError:
        return
    raise AssertionError('unexpected online action')
