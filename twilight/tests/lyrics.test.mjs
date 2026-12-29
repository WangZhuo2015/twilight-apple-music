import {test} from 'node:test'
import assert from 'node:assert/strict'
import {groupLines,lineAt} from '../web/music/lyrics.js'

test('highlight by confirmed milliseconds including rests, equal timestamps and reverse seeks',()=>{
  const groups=groupLines([[1520,'one'],[3955,'two'],[3955,'three'],[39410,'four']],104)
  assert.deepEqual(groups,[{ms:1520,text:'one'},{ms:3955,text:'two\nthree'},{ms:39410,text:'four'}])
  for (const [point,want] of [[0,-1],[1519,-1],[1520,0],[3954,0],[3955,1],[40000,2],[3200,0]]) {
    assert.equal(lineAt(groups,point),want)
  }
})

test('plain text has no timestamps, links or automatic highlighting',()=>{
  const groups=groupLines([[-1,'<span>'],[-1,'second']],104)
  assert.equal(groups.length,2)
  assert.equal(groups[0].text,'<span>')
  assert.equal(lineAt(groups,100000),-1)
})

test('bad timing stays readable and never creates an invalid seek target',()=>{
  for (const data of [[],null,[null],[[3.5,'bad']],[[-4,'a']],[['1','a']],[[1,' ']],[[1,20]]])
    assert.deepEqual(groupLines(data,120),[])
  for (const data of [[[800,'ok'],[401,'b']],[[0,'ok'],[-1,'bad']],[[200000,'a']]]) {
    const rows=groupLines(data,120)
    assert.equal(rows.length,data.length)
    assert.equal(lineAt(rows,100000),-1)
  }
  assert.deepEqual(groupLines([null,[0,'valid']],120),[{ms:0,text:'valid'}])
})

test('long transcripts and long paragraphs keep their last characters',()=>{
  const rows = Array.from({length:1700},(_,i)=>[i,'甲'.repeat(700)])
  assert.equal(groupLines(rows,120)[1699].text,rows[1699][1])
})
