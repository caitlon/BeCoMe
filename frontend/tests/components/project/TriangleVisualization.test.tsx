import { describe, it, expect } from 'vitest';
import { render, screen } from '@tests/utils';
import { TriangleVisualization } from '@/components/project';
import { createProjectWithRole, createOpinion, createCalculationResult } from '@tests/factories/project';

describe('TriangleVisualization - Scale Labels', () => {
  it('renders the scale min and max labels with the unit appended to the max', () => {
    const project = createProjectWithRole({ scale_min: 0, scale_max: 100, scale_unit: '%' });
    const result = createCalculationResult();

    const { container } = render(
      <TriangleVisualization result={result} project={project} showIndividual={false} opinions={[]} />
    );

    const texts = Array.from(container.querySelectorAll('text')).map((el) => el.textContent);
    expect(texts).toContain('0');
    expect(texts).toContain('100 %');
  });

  it('keeps a long number or unit at either end inside the drawing', () => {
    const project = createProjectWithRole({ scale_min: -1000000000000, scale_max: 100, scale_unit: 'CZK billion' });

    render(
      <TriangleVisualization result={createCalculationResult()} project={project} showIndividual={false} opinions={[]} />
    );

    const [min, max] = screen.getAllByTestId('axis-label');
    expect(min).toHaveAttribute('text-anchor', 'start');
    expect(min).toHaveAttribute('x', '0');
    expect(max).toHaveAttribute('text-anchor', 'end');
    expect(max).toHaveAttribute('x', '400');
  });

  it('omits the unit suffix when the scale has no unit', () => {
    const project = createProjectWithRole({ scale_min: 0, scale_max: 100, scale_unit: '' });
    const result = createCalculationResult();

    const { container } = render(
      <TriangleVisualization result={result} project={project} showIndividual={false} opinions={[]} />
    );

    const texts = Array.from(container.querySelectorAll('text')).map((el) => el.textContent);
    expect(texts).toContain('100');
  });

  it('is an image with a title and the values of the three measures in its description', () => {
    const project = createProjectWithRole();
    const result = createCalculationResult();

    const { container } = render(
      <TriangleVisualization result={result} project={project} showIndividual={false} opinions={[]} />
    );

    expect(screen.getByRole('img', { name: /arithmetic mean, median/i })).toBeInTheDocument();
    expect(container.querySelector('desc')?.textContent).toBe(
      'Mean: Lower 32.00, Peak 50.00, Upper 70.00, Centroid 50.67. ' +
        'Median: Lower 38.00, Peak 54.00, Upper 66.00, Centroid 52.67. ' +
        'Best: Lower 35.00, Peak 52.00, Upper 68.00, Centroid 51.67.',
    );
  });

  it('names each measure and draws its line and triangle with its own dash or width', () => {
    render(
      <TriangleVisualization result={createCalculationResult()} project={createProjectWithRole()} showIndividual={false} opinions={[]} />
    );

    expect(screen.getByTestId('mean-label')).toHaveTextContent('Mean 50.67');
    expect(screen.getByTestId('median-label')).toHaveTextContent('Median 52.67');
    expect(screen.getByTestId('best-label')).toHaveTextContent('Best 51.67');
    for (const part of ['line', 'triangle']) {
      const looks = ['mean', 'median', 'best'].map((measure) => {
        const drawn = screen.getByTestId(`${measure}-${part}`);
        return `${drawn.getAttribute('stroke-dasharray')} ${drawn.getAttribute('stroke-width')}`;
      });
      expect(new Set(looks).size).toBe(3);
    }
  });
});

describe('TriangleVisualization - Individual Opinions', () => {
  it('does not render individual opinion polygons when showIndividual is false', () => {
    const project = createProjectWithRole();
    const result = createCalculationResult();
    const opinions = [createOpinion(), createOpinion()];

    const { container } = render(
      <TriangleVisualization result={result} project={project} showIndividual={false} opinions={opinions} />
    );

    // 3 fixed polygons: arithmetic mean, median, best compromise
    expect(container.querySelectorAll('polygon')).toHaveLength(3);
  });

  it('renders one extra polygon per opinion when showIndividual is true', () => {
    const project = createProjectWithRole();
    const result = createCalculationResult();
    const opinions = [createOpinion(), createOpinion()];

    const { container } = render(
      <TriangleVisualization result={result} project={project} showIndividual opinions={opinions} />
    );

    // 3 fixed polygons + 1 per individual opinion
    expect(container.querySelectorAll('polygon')).toHaveLength(3 + opinions.length);
  });
});
