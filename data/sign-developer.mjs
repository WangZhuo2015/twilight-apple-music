// Sign on the developer machine. The private key never goes to the player.
import { createPrivateKey, sign } from 'node:crypto'
import { closeSync, constants, fstatSync, openSync, readFileSync, writeFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'

const encode = object => Buffer.from(JSON.stringify(object)).toString('base64url')

export function issue(team, keyId, pem, now = Math.floor(Date.now() / 1000)) {
    if (![team, keyId].every(v => typeof v === 'string' && /^[A-Z0-9]{10}$/.test(v))) {
        throw new Error('Invalid identifier')
    }
    const key = createPrivateKey({ key: pem, format: 'pem' })
    if (key.asymmetricKeyType !== 'ec' || key.asymmetricKeyDetails?.namedCurve !== 'prime256v1') {
        throw new Error('Expected a Media Services P-256 key')
    }
    const header = encode({ alg: 'ES256', kid: keyId })
    const claims = encode({ iss: team, iat: now, exp: now + 30 * 86400 })
    const message = header + '.' + claims
    const signature = sign('sha256', Buffer.from(message), { key, dsaEncoding: 'ieee-p1363' })
    return message + '.' + signature.toString('base64url')
}

export function provision(team, keyId, input, output) {
    if (!output.endsWith('.musickit.json')) throw new Error('Unexpected output suffix')
    const fd = openSync(input, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
    try {
        const info = fstatSync(fd)
        if (!info.isFile() || info.uid !== process.getuid() || (info.mode & 0o077) || info.size > 16384) {
            throw new Error('Private key permissions')
        }
        const bytes = readFileSync(fd)
        try {
            const developerToken = issue(team, keyId, bytes)
            writeFileSync(output, JSON.stringify({ developerToken }), { flag: 'wx', mode: 0o600 })
        } finally {
            bytes.fill(0)
        }
    } finally {
        closeSync(fd)
    }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
    try {
        if (process.argv.length !== 6) throw new Error()
        provision(...process.argv.slice(2))
        console.log('已签发 30 天有效的应用凭证。请保护输出文件。')
    } catch {
        console.error('签发失败。请检查 Team ID、Key ID、私钥权限及输出文件是否已存在。')
        process.exitCode = 1
    }
}
