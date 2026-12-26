import { act, render, screen, waitFor } from '@tests/utils'
import { deferred } from '@tests/support/deferred'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, it, expect, vi } from 'vitest'
import { DeleteConfirmModal } from '@/components/modals/DeleteConfirmModal'

/** A page with the button that asks, and a neighbour to take the focus afterwards. */
function AskingPage({
  onConfirm,
  focusAfter,
}: Readonly<{
  onConfirm: (close: () => void) => Promise<void>
  focusAfter: () => HTMLElement | null
}>) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Ask
      </button>
      <button type="button">Neighbour</button>
      <DeleteConfirmModal
        open={open}
        onOpenChange={setOpen}
        title="Remove?"
        description="It goes."
        confirmText="Remove"
        onConfirm={() => onConfirm(() => setOpen(false))}
        focusAfter={focusAfter}
      />
    </>
  )
}

const neighbour = () => screen.queryByRole('button', { name: 'Neighbour', hidden: true })

describe('DeleteConfirmModal', () => {
  const defaultProps = {
    open: true,
    onOpenChange: vi.fn(),
    title: 'Delete Project',
    description: 'Are you sure you want to delete this project?',
    onConfirm: vi.fn().mockResolvedValue(undefined),
  }

  it('renders title and description', () => {
    render(<DeleteConfirmModal {...defaultProps} />)

    expect(screen.getByText('Delete Project')).toBeInTheDocument()
    expect(screen.getByText('Are you sure you want to delete this project?')).toBeInTheDocument()
  })

  it('asks as an alert dialog with the focus on Cancel', () => {
    render(<DeleteConfirmModal {...defaultProps} details={['All invitations']} />)

    const question = screen.getByRole('alertdialog', { name: 'Delete Project' })
    expect(question).toHaveAccessibleDescription(
      /^Are you sure you want to delete this project\? .*All invitations.* This action cannot be undone\.$/
    )
    expect(screen.getByRole('button', { name: /cancel/i })).toHaveFocus()
  })

  it.each([
    ['says that it cannot be undone', undefined, true],
    ['leaves that out for what can be done again', false, false],
  ])('%s', (_case, irreversible, shown) => {
    render(<DeleteConfirmModal {...defaultProps} irreversible={irreversible} />)

    expect(screen.queryByText('This action cannot be undone.') !== null).toBe(shown)
  })

  it('keeps the focus inside after a request that failed', async () => {
    const user = userEvent.setup()
    const confirmation = deferred<void>()
    render(<DeleteConfirmModal {...defaultProps} onConfirm={() => confirmation.promise} />)

    await user.click(screen.getByRole('button', { name: /delete/i }))
    // The pages report the failure themselves, resolve and leave the question open.
    await act(async () => confirmation.resolve())

    expect(screen.getByRole('alertdialog')).toContainElement(document.activeElement as HTMLElement)
  })

  it('renders details list when provided', () => {
    render(
      <DeleteConfirmModal
        {...defaultProps}
        details={['All opinions will be deleted', 'All invitations will be cancelled']}
      />
    )

    const items = screen.getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0]).toHaveTextContent('All opinions will be deleted')
    expect(items[1]).toHaveTextContent('All invitations will be cancelled')
  })

  it('calls onOpenChange with false when cancel button is clicked', async () => {
    const user = userEvent.setup()
    const onOpenChange = vi.fn()

    render(<DeleteConfirmModal {...defaultProps} onOpenChange={onOpenChange} />)

    await user.click(screen.getByRole('button', { name: /cancel/i }))

    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false)
  })

  it('calls onConfirm when confirm button is clicked', async () => {
    const user = userEvent.setup()
    const onConfirm = vi.fn().mockResolvedValue(undefined)

    render(<DeleteConfirmModal {...defaultProps} onConfirm={onConfirm} />)

    await user.click(screen.getByRole('button', { name: /delete/i }))

    await waitFor(() => {
      expect(onConfirm).toHaveBeenCalledExactlyOnceWith()
    })
  })

  it('ignores a re-entrant confirm from a double-click (calls onConfirm only once)', async () => {
    const onConfirm = vi.fn().mockImplementation(() => new Promise(() => {}))

    render(<DeleteConfirmModal {...defaultProps} onConfirm={onConfirm} />)

    const button = screen.getByRole('button', { name: /delete/i })
    // Both clicks in one act: fireEvent would render between them, and the button of a
    // running confirm swallows the second click by itself.
    act(() => {
      button.click()
      button.click()
    })

    await waitFor(() => {
      expect(onConfirm).toHaveBeenCalledTimes(1)
    })
  })

  it('stays open while the confirmation is sent', async () => {
    const user = userEvent.setup()
    const onOpenChange = vi.fn()
    const confirmation = deferred<void>()

    render(
      <DeleteConfirmModal
        {...defaultProps}
        onOpenChange={onOpenChange}
        onConfirm={() => confirmation.promise}
      />
    )

    await user.click(screen.getByRole('button', { name: /delete/i }))
    await user.keyboard('{Escape}')
    expect(screen.getByRole('button', { name: 'Close' })).toBeDisabled()
    expect(screen.getByRole('button', { name: /cancel/i })).toBeDisabled()
    expect(onOpenChange).not.toHaveBeenCalled()

    await act(async () => confirmation.resolve())
    expect(screen.getByRole('button', { name: 'Close' })).toBeEnabled()
    await user.keyboard('{Escape}')
    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false)
  })

  it('shows loading state during confirmation', async () => {
    const user = userEvent.setup()
    let resolveConfirm: (value?: unknown) => void
    const onConfirm = vi.fn().mockImplementation(
      () => new Promise((resolve) => { resolveConfirm = resolve })
    )

    render(
      <DeleteConfirmModal
        {...defaultProps}
        onConfirm={onConfirm}
        loadingText="Deleting..."
      />
    )

    await user.click(screen.getByRole('button', { name: /delete/i }))

    expect(screen.getByText('Deleting...')).toBeInTheDocument()

    resolveConfirm!()

    await waitFor(() => {
      expect(screen.queryByText('Deleting...')).not.toBeInTheDocument()
    })
  })

  it('gives the focus to what focusAfter named before the request, once it has succeeded', async () => {
    const user = userEvent.setup()
    const focusAfter = vi.fn(neighbour)
    const onConfirm = vi.fn(async (close: () => void) => close())
    render(<AskingPage onConfirm={onConfirm} focusAfter={focusAfter} />)

    screen.getByRole('button', { name: 'Ask' }).focus()
    await user.keyboard('{Enter}')
    expect(focusAfter).not.toHaveBeenCalled()
    screen.getByRole('button', { name: 'Remove' }).focus()
    await user.keyboard('{Enter}')

    await waitFor(() => expect(screen.getByRole('button', { name: 'Neighbour' })).toHaveFocus())
    expect(focusAfter.mock.invocationCallOrder[0]).toBeLessThan(onConfirm.mock.invocationCallOrder[0])
  })

  it('goes back to the opener when the person closes the question after a failed try', async () => {
    const user = userEvent.setup()
    // A failed request: the page reports it, resolves and leaves the question open.
    const onConfirm = vi.fn().mockResolvedValue(undefined)
    render(<AskingPage onConfirm={onConfirm} focusAfter={neighbour} />)
    const opener = screen.getByRole('button', { name: 'Ask' })

    opener.focus()
    await user.keyboard('{Enter}')
    screen.getByRole('button', { name: 'Remove' }).focus()
    await user.keyboard('{Enter}')
    screen.getByRole('button', { name: /cancel/i }).focus()
    await user.keyboard('{Enter}')

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument())
    await waitFor(() => expect(opener).toHaveFocus())
  })
})
