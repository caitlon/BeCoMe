import { describe, expect, it, vi } from 'vitest'

describe('the finish handler of a Web Animation in the test DOM', () => {
  it('runs with the animation as `this`, as in a browser', () => {
    // GIVEN
    const animation = document.createElement('div').animate({ opacity: [0, 1] }, 1000)
    const onFinish = vi.fn()
    animation.onfinish = onFinish

    // WHEN
    animation.finish()

    // THEN
    expect(onFinish).toHaveBeenCalledOnce()
    expect(onFinish.mock.contexts[0]).toBe(animation)
  })

  it('leaves a handler that the finish handler has set', () => {
    // GIVEN
    const animation = document.createElement('div').animate({ opacity: [0, 1] }, 1000)
    const next = () => {}
    animation.onfinish = function onFinish(this: Animation) {
      this.onfinish = next
    }

    // WHEN
    animation.finish()

    // THEN
    expect(animation.onfinish).toBe(next)
  })
})
