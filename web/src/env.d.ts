declare module 'plotly.js-basic-dist-min' {
  import type { Config, Data, Layout } from 'plotly.js';

  const Plotly: {
    react(
      target: HTMLElement,
      data: Data[],
      layout?: Partial<Layout>,
      config?: Partial<Config>,
    ): Promise<unknown>;
    purge(target: HTMLElement): void;
    Plots: { resize(target: HTMLElement): void };
  };
  export default Plotly;
}
