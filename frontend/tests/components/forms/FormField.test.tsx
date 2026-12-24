import { createRef } from 'react'
import { render, screen } from '@tests/utils'
import userEvent from '@testing-library/user-event'
import { describe, it, expect, vi } from 'vitest'
import { FormField, FormTextarea } from '@/components/forms/FormField'

describe('FormField', () => {
  it('renders label and input with correct association', () => {
    render(<FormField label="Email" name="email" />)

    const input = screen.getByLabelText('Email')
    expect(input).toBeInTheDocument()
    expect(input).toHaveAttribute('name', 'email')
  })

  it('displays error message and sets aria-invalid', () => {
    render(
      <FormField
        label="Email"
        name="email"
        error={{ type: 'required', message: 'Email is required' }}
      />
    )

    expect(screen.getByText('Email is required')).toBeInTheDocument()
    expect(screen.getByLabelText('Email')).toHaveAttribute('aria-invalid', 'true')
  })

  it("shows the error border and keeps the caller's class", () => {
    const { rerender } = render(<FormField label="Email" name="email" className="font-mono" />)
    const input = screen.getByLabelText('Email')
    expect(input).toHaveClass('font-mono')
    expect(input).not.toHaveClass('border-destructive')

    rerender(
      <FormField
        label="Email"
        name="email"
        className="font-mono"
        error={{ type: 'required', message: 'Email is required' }}
      />
    )

    expect(input).toHaveClass('font-mono', 'border-destructive')
  })

  it('calls onChange when user types', async () => {
    const user = userEvent.setup()
    const handleChange = vi.fn()

    render(<FormField label="Email" name="email" onChange={handleChange} />)

    await user.type(screen.getByLabelText('Email'), 'test@example.com')

    expect(handleChange).toHaveBeenCalled()
  })

  it('hands its ref to the input', () => {
    const ref = createRef<HTMLInputElement>()

    render(<FormField ref={ref} label="Email" name="email" />)

    expect(ref.current).toBe(screen.getByLabelText('Email'))
  })
})

describe('FormField - aria-describedby', () => {
  it('sets aria-describedby to error id when only error is present', () => {
    render(
      <FormField
        label="Email"
        name="email"
        error={{ type: 'required', message: 'Required' }}
      />
    )

    const input = screen.getByLabelText('Email')
    const describedBy = input.getAttribute('aria-describedby')
    expect(describedBy).toContain('error')
  })

  it('uses id prop for field identification when provided', () => {
    render(
      <FormField
        label="Email"
        id="custom-email-id"
        name="email"
      />
    )

    const input = screen.getByLabelText('Email')
    expect(input).toHaveAttribute('id', 'custom-email-id')
  })

  it('falls back to name for field identification when id not provided', () => {
    render(
      <FormField
        label="Email"
        name="email-field"
      />
    )

    const input = screen.getByLabelText('Email')
    expect(input).toHaveAttribute('id', 'email-field')
  })

  it('generates id when neither id nor name provided', () => {
    render(
      <FormField
        label="Email"
      />
    )

    const input = screen.getByLabelText('Email')
    expect(input).toHaveAttribute('id')
    expect(input.id).toBeTruthy()
  })
})

describe('FormTextarea', () => {
  it('renders textarea with label', () => {
    render(<FormTextarea label="Description" name="description" />)

    expect(screen.getByLabelText('Description')).toBeInTheDocument()
  })

  it('displays error message', () => {
    render(
      <FormTextarea
        label="Description"
        name="description"
        error={{ type: 'required', message: 'Description is required' }}
      />
    )

    expect(screen.getByText('Description is required')).toBeInTheDocument()
  })

  it('generates id when neither id nor name provided', () => {
    render(
      <FormTextarea
        label="Description"
      />
    )

    const textarea = screen.getByLabelText('Description')
    expect(textarea).toHaveAttribute('id')
    expect(textarea.id).toBeTruthy()
  })

  it('hands its ref to the textarea', () => {
    const ref = createRef<HTMLTextAreaElement>()

    render(<FormTextarea ref={ref} label="Description" name="description" />)

    expect(ref.current).toBe(screen.getByLabelText('Description'))
  })
})
