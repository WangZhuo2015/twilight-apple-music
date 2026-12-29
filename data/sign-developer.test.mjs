import { test } from 'node:test'
import assert from 'node:assert/strict'
import { generateKeyPairSync, verify } from 'node:crypto'
import { mkdtempSync, readFileSync, writeFileSync, statSync, chmodSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { issue, provision } from './sign-developer.mjs'

const { publicKey, privateKey } = generateKeyPairSync('ec', { namedCurve: 'prime256v1' })
const pem = privateKey.export({ type: 'pkcs8', format: 'pem' })
const decode = data => JSON.parse(Buffer.from(data, 'base64url').toString())

test('Apple developer JWT uses a fixed lifetime and ES256', () => {
    const [header, body, signature] = issue('ABCDEFGHIJ', '0123456789', pem, 1000).split('.')
    assert.deepEqual(decode(header), { alg: 'ES256', kid: '0123456789' })
    assert.deepEqual(decode(body), { iss: 'ABCDEFGHIJ', iat: 1000, exp: 1000 + 30 * 86400 })
    assert.equal(verify('sha256', Buffer.from(header + '.' + body),
        { key: publicKey, dsaEncoding: 'ieee-p1363' }, Buffer.from(signature, 'base64url')), true)
    assert.throws(() => issue('invalid', '0123456789', pem))
})

test('rejects public keys on disk, creates a private file, never overwrites', t => {
    const dir = mkdtempSync(join(tmpdir(), 'sign-test-'))
    t.after(() => rmSync(dir, { recursive: true }))
    const input = join(dir, 'key.p8'), output = join(dir, 'device.musickit.json')
    writeFileSync(input, pem, { mode: 0o600 })
    const run = () => provision('ABCDEFGHIJ', '0123456789', input, output)
    chmodSync(input, 0o644)
    assert.throws(run)
    chmodSync(input, 0o600)
    run()
    assert.equal(statSync(output).mode & 0o777, 0o600)
    assert.deepEqual(Object.keys(JSON.parse(readFileSync(output))), ['developerToken'])
    assert.throws(run)
})
