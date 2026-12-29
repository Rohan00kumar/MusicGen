import '@testing-library/jest-dom'
import { render, screen } from '@testing-library/react'
import React from 'react'
import { describe, expect, it } from 'vitest'
import { Sidebar } from '../components/Sidebar'
import { StatusBadge } from '../components/StatusBadge'

describe('AutoTune AI Studio UI Components', () => {
  it('renders StatusBadge labels cleanly', () => {
    render(<StatusBadge status="AWAITING_APPROVAL" />)
    expect(screen.getByText('AWAITING APPROVAL')).toBeInTheDocument()
  })

  it('renders all 8 studio navigation items and Zero-Cost badge', () => {
    render(<Sidebar activePage="overview" onSelect={() => {}} unreadNotifications={2} />)
    expect(screen.getByText('AutoTune AI Studio')).toBeInTheDocument()
    expect(screen.getByText('Workflow Studio')).toBeInTheDocument()
    expect(screen.getByText('Music Library')).toBeInTheDocument()
    expect(screen.getByText('Poster Studio')).toBeInTheDocument()
    expect(screen.getByText('Video Studio')).toBeInTheDocument()
    expect(screen.getByText('Publishing Studio')).toBeInTheDocument()
    expect(screen.getByText('Analytics')).toBeInTheDocument()
    expect(screen.getByText('Settings')).toBeInTheDocument()
    expect(screen.getByText('Zero-Cost Guard Active')).toBeInTheDocument()
  })
})
