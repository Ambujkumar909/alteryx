import { useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { CATEGORIES, toolsByCategory, categoryColorVar } from '../../shared/registry';
import type { CategoryId, ToolMeta } from '../../shared/types';
import { useStore } from '../../shared/store';
import './ribbon.css';

export function ToolRibbon() {
  const [active, setActive] = useState<CategoryId>('favorites');
  const tools = toolsByCategory(active);
  const colorVar = categoryColorVar(active);

  return (
    <div className="v-ribbon">
      <div className="v-ribbon-tabs">
        {CATEGORIES.map((c) => (
          <button
            key={c.id}
            className={`v-tab ${active === c.id ? 'active' : ''}`}
            onClick={() => setActive(c.id)}
            style={{ ['--tab-color' as string]: `var(${c.colorVar})` }}
          >
            <span className="v-tab-dot" />
            {c.label}
          </button>
        ))}
      </div>
      <div className="v-ribbon-tools">
        {tools.map((tool) => (
          <ToolTile key={tool.toolId} tool={tool} colorVar={colorVar} />
        ))}
        {tools.length === 0 && <div className="v-ribbon-empty">No tools in this category.</div>}
      </div>
    </div>
  );
}

function ToolTile({ tool, colorVar }: { tool: ToolMeta; colorVar: string }) {
  const addNode = useStore((s) => s.addNode);
  const color = `var(${tool.category === 'favorites' ? categoryColorVar(tool.category) : colorVar})`;
  const catColor = `var(${categoryColorVar(tool.category)})`;

  const onDragStart = (e: React.DragEvent) => {
    e.dataTransfer.setData('application/velocity-tool', tool.toolId);
    e.dataTransfer.effectAllowed = 'copy';
  };

  const onDblClick = () => {
    // drop into a sensible spot; canvas will center it
    addNode(tool.toolId, 260 + Math.random() * 120, 220 + Math.random() * 120);
  };

  return (
    <div
      className="v-tile"
      draggable
      onDragStart={onDragStart}
      onDoubleClick={onDblClick}
      title={`${tool.name} — ${tool.blurb}\nDouble-click or drag to canvas`}
      style={{ ['--tc' as string]: tool.category === 'favorites' ? catColor : color }}
    >
      <div className="v-tile-ico">
        <Icon name={tool.icon} size={19} strokeWidth={1.9} />
        {tool.runnable && <span className="v-tile-live" title="Live engine tool" />}
      </div>
      <span className="v-tile-name">{tool.name}</span>
    </div>
  );
}
