import { describe, it, expect } from 'vitest';
import { neighbourControl } from '@/lib/focus';

const list = () => {
  const root = document.createElement('ul');
  root.innerHTML = [
    '<li id="first"><a href="/one">One</a><button type="button">More</button></li>',
    '<li id="middle"><button type="button">Two</button></li>',
    '<li id="last"><span>Three</span><a href="/three">Three</a></li>',
  ].join('');
  return (id: string) => root.querySelector(`#${id}`);
};

describe('neighbourControl', () => {
  it('takes the first control of the next item', () => {
    expect(neighbourControl(list()('middle'))?.getAttribute('href')).toBe('/three');
  });

  it('takes the first control of the item before when there is no next', () => {
    expect(neighbourControl(list()('last'))?.textContent).toBe('Two');
  });

  it('passes over a next item that is not among those that count', () => {
    expect(neighbourControl(list()('middle'), '#first')?.getAttribute('href')).toBe('/one');
  });

  it('gives nothing for an item with no neighbour, or for no item', () => {
    const alone = document.createElement('li');

    expect(neighbourControl(alone)).toBeNull();
    expect(neighbourControl(null)).toBeNull();
  });
});
