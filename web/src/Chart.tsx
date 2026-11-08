import { useEffect, useRef } from 'react';
import type { Data, Layout } from 'plotly.js';

const colors = ['#2f7d68', '#5b9a87', '#86b3a2', '#b7c9b6', '#d8e0d2'];
const emptyLayout: Partial<Layout> = {};

type PlotlyApi = {
  react(
    target: HTMLElement,
    data: Data[],
    layout?: Partial<Layout>,
    config?: Record<string, unknown>,
  ): Promise<unknown>;
  purge(target: HTMLElement): void;
  Plots: { resize(target: HTMLElement): void };
};

export function Chart({
  data,
  layout = emptyLayout,
  height = 190,
}: {
  data: Data[];
  layout?: Partial<Layout>;
  height?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const plot = useRef<PlotlyApi | undefined>(undefined);

  useEffect(() => {
    const target = ref.current!;
    let width = target.clientWidth;
    const observer = new ResizeObserver(() => {
      if (!target.isConnected || !target.clientWidth || !target.clientHeight) return;
      if (target.clientWidth === width) return;
      width = target.clientWidth;
      if (plot.current) plot.current.Plots.resize(target);
    });
    observer.observe(target);
    return () => {
      observer.disconnect();
      plot.current?.purge(target);
    };
  }, []);

  useEffect(() => {
    let active = true;
    const target = ref.current;
    void import('plotly.js-basic-dist-min').then(({ default: Plotly }) => {
      if (!active || !target) return;
      plot.current = Plotly;
      void Plotly.react(
        target,
        data,
        {
          height,
          autosize: true,
          margin: { l: 42, r: 12, t: 10, b: 30 },
          paper_bgcolor: '#fff',
          plot_bgcolor: '#fff',
          font: { family: 'Inter, system-ui', size: 10, color: '#728078' },
          colorway: colors,
          xaxis: { showgrid: false, zeroline: false },
          yaxis: { gridcolor: '#edf0ed', zerolinecolor: '#cdd8d2' },
          bargap: 0.35,
          showlegend: false,
          ...layout,
        },
        { responsive: true, displaylogo: false, modeBarButtonsToRemove: ['lasso2d', 'select2d'] },
      );
    });
    return () => {
      active = false;
    };
  }, [data, layout, height]);

  return <div ref={ref} className="plot" style={{ minHeight: height }} />;
}
