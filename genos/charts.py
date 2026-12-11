"""Offline Matplotlib canvases; no data access or provider dependencies."""
from textwrap import fill
from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg


class ChartCanvas(FigureCanvasQTAgg):
    def __init__(self, component):
        self.component = component
        self.values = []
        self.state = ''
        super().__init__(Figure(figsize=(6, 3.5), layout='constrained'))
        self.setMinimumHeight(320)

    def render(self, values):
        self.values = values
        self.figure.clear()
        ax = self.figure.add_subplot(111)
        ax.set_title(self.component.label, wrap=True, parse_math=False)
        self.state = ''
        if not values:
            self.state = 'No records to display.'
        elif self.component.chart_type == 'pie':
            if any(value < 0 for _, value in values):
                self.state = 'Pie charts cannot display negative group totals. Use a bar chart.'
            elif not any(value > 0 for _, value in values):
                self.state = 'No positive values to display in this pie chart.'
            else:
                positive = [(label, value) for label, value in values if value > 0]
                # Scale before drawing to avoid float32 overflow inside pie().
                scale = max(value for _, value in positive)
                wedges, _ = ax.pie([value / scale for _, value in positive])
                legend = ax.legend(wedges, [fill(f'{label}: {value:g}', 24) for label, value in positive], loc='center left', bbox_to_anchor=(1, .5))
                for text in legend.get_texts():
                    text.set_parse_math(False)
        else:
            positions = list(range(len(values)))
            bars = ax.bar(positions, [value for _, value in values])
            ax.bar_label(bars, fmt='%g', padding=3, parse_math=False)
            ax.set_xticks(positions, [fill(label, 18) for label, _ in values], rotation=25, ha='right')
            for label in ax.get_xticklabels():
                label.set_parse_math(False)
            ax.axhline(0, linewidth=.7, color='gray')
            ax.set_ylabel('Count' if self.component.operation == 'count' else 'Sum')
        if self.state:
            ax.text(.5, .5, self.state, ha='center', va='center', wrap=True, transform=ax.transAxes, parse_math=False)
            ax.set_axis_off()
        self.draw_idle()
