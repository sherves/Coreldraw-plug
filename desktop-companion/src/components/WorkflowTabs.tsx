import type { KeyboardEvent } from 'react';

export const workflowTabs = [
  { id: 'generate', label: '选框生图' },
  { id: 'upscale', label: '高清重绘' },
  { id: 'vector', label: '模糊转矢量' },
  { id: 'layers', label: '死图拆层' },
] as const;

export type WorkflowTab = (typeof workflowTabs)[number]['id'];

export function WorkflowTabs({ active, onChange }: { active: WorkflowTab; onChange: (tab: WorkflowTab) => void }) {
  function moveFocus(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const last = workflowTabs.length - 1;
    let next: number;
    switch (event.key) {
      case 'ArrowRight': next = index === last ? 0 : index + 1; break;
      case 'ArrowLeft': next = index === 0 ? last : index - 1; break;
      case 'Home': next = 0; break;
      case 'End': next = last; break;
      default: return;
    }
    event.preventDefault();
    const id = workflowTabs[next].id;
    onChange(id);
    document.getElementById(`tab-${id}`)?.focus();
  }

  return (
    <nav className="workflow-tabs" role="tablist" aria-label="印前工具">
      {workflowTabs.map(({ id, label }, index) => (
        <button type="button" role="tab" id={`tab-${id}`} key={id} aria-selected={id === active}
          aria-controls={`panel-${id}`} tabIndex={id === active ? 0 : -1} onClick={() => onChange(id)}
          onKeyDown={event => moveFocus(event, index)}>
          {label}
        </button>
      ))}
    </nav>
  );
}

const pendingPanels = {
  upscale: {
    title: '高清重绘',
    description: '选中 CDR 位图后，可按原构图超分到 4K / 8K，或补充提示词重绘材质。',
    steps: ['读取原图和实际 DPI', '对比原图与重绘结果', '转 CMYK 并原位替换'],
  },
  vector: {
    title: '模糊转矢量',
    description: '适合标志、印章、雕花纹样和艺术字。真人与菜品实拍适合使用「高清重绘」。',
    steps: ['选定单色刻字或彩色标志', '预览净底重绘', '置入 CDR 原生闭合曲线'],
  },
  layers: {
    title: '死图拆层',
    description: '将合并海报拆成干净底图、透明主体与可编辑美工字。',
    steps: ['选中合并海报', '预览图层与识别文字', '装配为 CDR 可编辑模板'],
  },
} satisfies Record<Exclude<WorkflowTab, 'generate'>, { title: string; description: string; steps: string[] }>;

export function PendingPanel({ tab }: { tab: Exclude<WorkflowTab, 'generate'> }) {
  const panel = pendingPanels[tab];
  return (
    <div className="pending-panel">
      <div className="pending-heading">
        <h2>{panel.title}</h2>
        <span className="pending-state">尚未接通</span>
      </div>
      <p>{panel.description}</p>
      <ul className="pending-steps" aria-label="计划流程">
        {panel.steps.map(step => <li key={step}>{step}</li>)}
      </ul>
    </div>
  );
}
