import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { openTabBroadcast } from '@/lib/tab-broadcast'
import { FakeBroadcastChannel } from '@tests/support/fake-broadcast-channel'

const NAME = 'become-test'

const parseNumber = (data: unknown) => (typeof data === 'number' ? data : null)

describe('openTabBroadcast', () => {
  beforeEach(() => {
    FakeBroadcastChannel.reset()
    vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('delivers what another tab posts, as parsed, and never its own message back', () => {
    const own = vi.fn()
    const other = vi.fn()
    const mine = openTabBroadcast(NAME, parseNumber, own)
    openTabBroadcast(NAME, parseNumber, other).post(0)

    expect(own).toHaveBeenCalledExactlyOnceWith(0)
    expect(other).not.toHaveBeenCalled()
    mine.close()
  })

  it('calls nobody for a message the parser refuses', () => {
    const onMessage = vi.fn()
    const parse = vi.fn(parseNumber)
    const channel = openTabBroadcast(NAME, parse, onMessage)

    new FakeBroadcastChannel(NAME).postMessage('seven')

    expect(parse).toHaveBeenCalledExactlyOnceWith('seven')
    expect(onMessage).not.toHaveBeenCalled()
    channel.close()
  })

  it('stops delivering and frees the channel once closed', () => {
    const onMessage = vi.fn()
    const channel = openTabBroadcast(NAME, parseNumber, onMessage)
    expect(FakeBroadcastChannel.openCount(NAME)).toBe(1)

    channel.close()
    new FakeBroadcastChannel(NAME).postMessage(1)

    expect(FakeBroadcastChannel.openCount(NAME)).toBe(1)
    expect(onMessage).not.toHaveBeenCalled()
  })

  it('does not throw when a post lands on a closed channel', () => {
    const channel = openTabBroadcast(NAME, parseNumber, vi.fn())
    channel.close()

    expect(() => channel.post(1)).not.toThrow()
  })

  it('does nothing, and does not throw, where BroadcastChannel is not defined', () => {
    vi.stubGlobal('BroadcastChannel', undefined)
    const channel = openTabBroadcast(NAME, parseNumber, vi.fn())

    expect(() => {
      channel.post(1)
      channel.close()
    }).not.toThrow()
  })

  it('does nothing when the browser refuses to open the channel', () => {
    vi.stubGlobal(
      'BroadcastChannel',
      class {
        constructor() {
          throw new Error('SecurityError')
        }
      }
    )
    const channel = openTabBroadcast(NAME, parseNumber, vi.fn())

    expect(() => {
      channel.post(1)
      channel.close()
    }).not.toThrow()
  })
})
