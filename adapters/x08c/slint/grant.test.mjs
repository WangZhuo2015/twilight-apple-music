// Run the actual embedded consent page with an offline MusicKit substitute.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'

const source = readFileSync(new URL('music_grant.py', import.meta.url), 'utf8')
const script = source.match(/<script>([\s\S]*?)<\/script>/)[1]

async function page(accept) {
    const button = {}, label = {}, requests = []
    let ready
    runInNewContext(script, {
        location: { hash: '#test-challenge' },
        history: { replaceState() {} },
        document: {
            querySelector(id) { return id === '#connect' ? button : label },
            addEventListener(event, fn) {
                assert.equal(event, 'musickitloaded')
                ready = fn
            },
        },
        MusicKit: {
            async configure({ developerToken }) {
                assert.equal(developerToken, 'application')
                return {
                    isAuthorized: accept,
                    async authorize() { return 'approved' },
                }
            },
        },
        async fetch(path, params) {
            assert.equal(params.headers['X-Grant'], 'test-challenge')
            assert.equal(params.credentials, 'omit')
            assert.equal(params.redirect, 'error')
            requests.push([path, JSON.parse(params.body)])
            return { ok: true, json: async () => ({ developerToken: 'application' }) }
        },
    })
    await ready()
    assert.deepEqual(requests, [['/start', {}]])
    assert.equal(button.disabled, false)
    await button.onclick()
    return { requests, button }
}

test('forward the app grant only after explicit authorization', async () => {
    const { requests, button } = await page(true)
    assert.deepEqual(requests[1], ['/finish', { musicUserToken: 'approved' }])
    assert.equal(button.disabled, true)
})

test('a declined grant does not leave the page', async () => {
    const { requests, button } = await page(false)
    assert.equal(requests.length, 1)
    assert.equal(button.disabled, false)
})
