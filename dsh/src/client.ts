// DSH serves this browser half through its authenticated app and its shared React runtime.
(window as any).__ModuleLoader__.load({id:"longtemps-dsh", factory(require: any) {
  const React = require("react");
  const h = React.createElement;
  const {useState, useEffect, useRef} = React;

  const styles = `
    .dpm-panel{
      --dpm-card:color-mix(in srgb,var(--dsw-alias-bg-layer,Canvas) 82%,transparent);
      --dpm-card-strong:color-mix(in srgb,var(--dsw-alias-bg-layer,Canvas) 94%,transparent);
      --dpm-soft:color-mix(in srgb,var(--dsw-alias-label-primary,CanvasText) 5%,transparent);
      --dpm-soft-strong:color-mix(in srgb,var(--dsw-alias-label-primary,CanvasText) 9%,transparent);
      --dpm-border:var(--dsw-alias-border-primary,#8886);
      --dpm-text:var(--dsw-alias-label-primary,CanvasText);
      --dpm-secondary:var(--dsw-alias-label-secondary,color-mix(in srgb,CanvasText 66%,transparent));
      --dpm-error:var(--dsw-alias-status-error,#c2413b);
      color:var(--dpm-text);
      font:inherit;
      font-size:14px;
      line-height:1.6;
      width:100%;
      max-width:1120px;
      min-width:0;
      margin:0 auto;
      container-type:inline-size;
      container-name:dpm;
    }
    .dpm-panel *{box-sizing:border-box}
    .dpm-panel [hidden]{display:none!important}
    .dpm-panel h2,.dpm-panel h3,.dpm-panel h4,.dpm-panel p{margin:0}
    .dpm-panel h2{font-size:24px;line-height:1.25;letter-spacing:-.01em}
    .dpm-panel h3{font-size:16px;line-height:1.35}
    .dpm-panel h4{font-size:14px;line-height:1.4}
    .dpm-panel p{overflow-wrap:anywhere}
    .dpm-panel a{color:inherit;text-underline-offset:3px}
    .dpm-panel code{font-family:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace;overflow-wrap:anywhere}
    .dpm-panel .dpm-shell{min-width:0;padding:20px 28px 36px}
    .dpm-panel .dpm-header{display:grid;gap:5px;min-width:0}
    .dpm-panel .dpm-subtitle{color:var(--dpm-secondary);font-size:13px}
    .dpm-panel .dpm-tabs{
      display:flex;
      width:fit-content;
      max-width:100%;
      margin:18px 0 18px;
      padding:4px;
      gap:3px;
      border:1px solid var(--dpm-border);
      border-radius:12px;
      background:var(--dpm-soft);
    }
    .dpm-panel .dpm-tabs button{
      flex:1 1 auto;
      min-width:0;
      padding:8px 16px;
      border:0;
      border-radius:9px;
      background:transparent;
      color:var(--dpm-secondary);
      white-space:nowrap;
    }
    .dpm-panel .dpm-tabs button[aria-selected=true]{
      color:var(--dpm-text);
      background:var(--dsw-alias-bg-base,Canvas);
      box-shadow:0 1px 2px color-mix(in srgb,CanvasText 14%,transparent),0 0 0 1px color-mix(in srgb,CanvasText 5%,transparent);
      font-weight:650;
    }
    .dpm-panel .dpm-stack{display:grid;gap:16px;min-width:0}
    .dpm-panel .dpm-card{
      min-width:0;
      padding:18px;
      border:1px solid var(--dpm-border);
      border-radius:16px;
      background:var(--dsw-alias-bg-layer,Canvas);
      background:var(--dpm-card);
      box-shadow:0 1px 2px color-mix(in srgb,CanvasText 7%,transparent),0 8px 28px color-mix(in srgb,CanvasText 4%,transparent);
    }
    .dpm-panel .dpm-card-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;min-width:0}
    .dpm-panel .dpm-card-head>div{display:grid;gap:3px;min-width:0}
    .dpm-panel .dpm-card-head .dpm-muted{max-width:70ch}
    .dpm-panel .dpm-section{display:grid;gap:12px;min-width:0}
    .dpm-panel .dpm-subcard{
      display:grid;
      gap:12px;
      min-width:0;
      padding:14px;
      border:1px solid color-mix(in srgb,var(--dpm-border) 72%,transparent);
      border-radius:13px;
      background:var(--dpm-soft);
    }
    .dpm-panel .dpm-role-layout,.dpm-panel .dpm-toggle-grid,.dpm-panel .dpm-source-grid,.dpm-panel .dpm-guide-grid{display:grid;gap:14px;min-width:0}
    .dpm-panel .dpm-field{display:grid;gap:6px;min-width:0}
    .dpm-panel .dpm-field>span{font-weight:650}
    .dpm-panel .dpm-field small{color:var(--dpm-secondary);font-size:12px;line-height:1.5}
    .dpm-panel button,.dpm-panel input,.dpm-panel select,.dpm-panel textarea{font:inherit;color:inherit}
    .dpm-panel .dpm-btn{
      display:inline-flex;
      align-items:center;
      justify-content:center;
      min-height:36px;
      max-width:100%;
      padding:7px 13px;
      border:1px solid var(--dpm-border);
      border-radius:10px;
      background:var(--dsw-alias-bg-base,Canvas);
      color:var(--dpm-text);
      cursor:pointer;
      text-decoration:none;
      transition:background-color .15s ease,border-color .15s ease,box-shadow .15s ease,opacity .15s ease;
    }
    .dpm-panel .dpm-btn:hover:not(:disabled){background:var(--dpm-soft-strong);border-color:color-mix(in srgb,var(--dpm-text) 28%,var(--dpm-border))}
    .dpm-panel .dpm-btn:disabled,.dpm-panel .dpm-btn[aria-disabled=true]{cursor:not-allowed;opacity:.52}
    .dpm-panel .dpm-primary{
      border-color:var(--dsw-alias-label-primary,CanvasText);
      background:var(--dsw-alias-label-primary,CanvasText);
      color:var(--dsw-alias-bg-base,Canvas);
      font-weight:650;
    }
    .dpm-panel .dpm-primary:hover:not(:disabled){
      border-color:var(--dsw-alias-label-primary,CanvasText);
      background:color-mix(in srgb,var(--dsw-alias-label-primary,CanvasText) 88%,var(--dsw-alias-bg-base,Canvas));
    }
    .dpm-panel .dpm-danger{color:var(--dpm-error);border-color:color-mix(in srgb,var(--dpm-error) 46%,var(--dpm-border))}
    .dpm-panel .dpm-actions{display:flex;align-items:center;flex-wrap:wrap;gap:9px;min-width:0}
    .dpm-panel .dpm-actions>.dpm-btn,.dpm-panel .dpm-actions>a.dpm-btn{flex:0 1 auto}
    .dpm-panel .dpm-field input,.dpm-panel .dpm-field select,.dpm-panel textarea{
      width:100%;
      min-width:0;
      border:1px solid var(--dpm-border);
      border-radius:10px;
      background:var(--dsw-alias-bg-base,Canvas);
      color:var(--dpm-text);
    }
    .dpm-panel .dpm-field input,.dpm-panel .dpm-field select{min-height:40px;padding:8px 11px}
    .dpm-panel textarea{
      display:block;
      min-height:280px;
      padding:14px 16px;
      resize:vertical;
      line-height:1.78;
      font-size:14px;
      border-radius:13px;
    }
    .dpm-panel textarea[readonly]{color:var(--dpm-secondary);background:var(--dpm-soft)}
    .dpm-panel .dpm-fieldset{display:grid;gap:16px;min-width:0;margin:0;padding:0;border:0}
    .dpm-panel .dpm-fieldset:disabled{opacity:.78}
    .dpm-panel .dpm-toggle{
      display:flex;
      align-items:flex-start;
      gap:12px;
      min-width:0;
      padding:14px;
      border:1px solid color-mix(in srgb,var(--dpm-border) 72%,transparent);
      border-radius:13px;
      background:var(--dpm-soft);
      cursor:pointer;
    }
    .dpm-panel .dpm-toggle input{
      flex:0 0 auto;
      width:18px;
      height:18px;
      margin:2px 0 0;
      accent-color:var(--dsw-alias-label-primary,#4678cc);
      cursor:pointer;
    }
    .dpm-panel .dpm-toggle-copy{display:grid;gap:2px;min-width:0}
    .dpm-panel .dpm-toggle-copy strong{font-weight:650}
    .dpm-panel .dpm-toggle-copy span{color:var(--dpm-secondary);font-size:12.5px;line-height:1.55}
    .dpm-panel .dpm-editor{display:grid;gap:7px;min-width:0}
    .dpm-panel .dpm-editor-head{display:flex;align-items:baseline;justify-content:space-between;flex-wrap:wrap;gap:6px}
    .dpm-panel .dpm-editor-head span{font-weight:650}
    .dpm-panel .dpm-editor-head small{color:var(--dpm-secondary);font-size:12px}
    .dpm-panel .dpm-muted{color:var(--dpm-secondary);font-size:13px}
    .dpm-panel .dpm-error{color:var(--dpm-error);font-size:13px}
    .dpm-panel .dpm-notice{
      padding:10px 12px;
      border:1px solid color-mix(in srgb,var(--dpm-error) 34%,var(--dpm-border));
      border-radius:11px;
      background:color-mix(in srgb,var(--dpm-error) 8%,transparent);
      color:var(--dpm-error);
      font-size:13px;
    }
    .dpm-panel .dpm-success{
      padding:10px 12px;
      border:1px solid color-mix(in srgb,var(--dpm-text) 18%,var(--dpm-border));
      border-radius:11px;
      background:var(--dpm-soft);
      font-size:13px;
    }
    .dpm-panel .dpm-pill{
      display:inline-flex;
      align-items:center;
      gap:6px;
      max-width:100%;
      padding:4px 9px;
      border:1px solid var(--dpm-border);
      border-radius:999px;
      background:var(--dpm-soft);
      color:var(--dpm-secondary);
      font-size:12px;
      white-space:nowrap;
    }
    .dpm-panel .dpm-pill::before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor;opacity:.8}
    .dpm-panel .dpm-progress{display:grid;gap:8px;min-width:0}
    .dpm-panel .dpm-progress-line{display:flex;align-items:baseline;justify-content:space-between;gap:12px;min-width:0}
    .dpm-panel .dpm-progress-line strong{font-size:13px}
    .dpm-panel .dpm-progress-line span{color:var(--dpm-secondary);font-size:12px}
    .dpm-panel .dpm-progress-track{
      height:8px;
      overflow:hidden;
      border-radius:999px;
      background:var(--dpm-soft-strong);
    }
    .dpm-panel .dpm-progress-bar{
      height:100%;
      min-width:0;
      border-radius:inherit;
      background:var(--dsw-alias-label-primary,CanvasText);
      transition:width .25s ease;
    }
    .dpm-panel .dpm-mini-stats,.dpm-panel .dpm-stat-grid{
      display:grid;
      grid-template-columns:repeat(auto-fit,minmax(min(150px,100%),1fr));
      gap:10px;
      min-width:0;
    }
    .dpm-panel .dpm-stat{
      display:grid;
      gap:3px;
      min-width:0;
      padding:12px 13px;
      border:1px solid color-mix(in srgb,var(--dpm-border) 72%,transparent);
      border-radius:13px;
      background:var(--dpm-soft);
    }
    .dpm-panel .dpm-stat-label{color:var(--dpm-secondary);font-size:12px;line-height:1.45}
    .dpm-panel .dpm-stat-value{font-size:21px;line-height:1.25;font-weight:700;letter-spacing:-.01em;overflow-wrap:anywhere}
    .dpm-panel .dpm-stat-note{color:var(--dpm-secondary);font-size:11.5px;line-height:1.45}
    .dpm-panel details{min-width:0}
    .dpm-panel summary{cursor:pointer;font-weight:650;list-style-position:inside}
    .dpm-panel summary::marker{color:var(--dpm-secondary)}
    .dpm-panel .dpm-danger-box{
      display:grid;
      gap:13px;
      min-width:0;
      margin-top:12px;
      padding:14px;
      border:1px solid color-mix(in srgb,var(--dpm-error) 34%,var(--dpm-border));
      border-radius:13px;
      background:color-mix(in srgb,var(--dpm-error) 6%,transparent);
    }
    .dpm-panel .dpm-danger-box strong{color:var(--dpm-error)}
    .dpm-panel .dpm-path-link{font-size:12.5px;overflow-wrap:anywhere}
    .dpm-panel .dpm-command{
      display:block;
      max-width:100%;
      padding:11px 12px;
      border:1px solid var(--dpm-border);
      border-radius:10px;
      background:var(--dsw-alias-bg-base,Canvas);
      font-size:12.5px;
      line-height:1.6;
      user-select:all;
    }
    .dpm-panel .dpm-url-row{display:grid;gap:8px;min-width:0}
    .dpm-panel .dpm-legend-grid{display:grid;gap:10px;min-width:0}
    .dpm-panel .dpm-legend{
      display:flex;
      align-items:flex-start;
      gap:12px;
      min-width:0;
      padding:13px;
      border:1px solid color-mix(in srgb,var(--dpm-border) 72%,transparent);
      border-radius:13px;
      background:var(--dpm-soft);
    }
    .dpm-panel .dpm-legend-mark{
      position:relative;
      flex:0 0 auto;
      width:24px;
      height:24px;
      margin-top:1px;
      border-radius:8px;
      border:1.5px solid currentColor;
    }
    .dpm-panel .dpm-legend-mark.core{color:#2f9e62;background:color-mix(in srgb,#2f9e62 16%,transparent)}
    .dpm-panel .dpm-legend-mark.pending{color:#c58a16;background:color-mix(in srgb,#c58a16 17%,transparent)}
    .dpm-panel .dpm-legend-mark.ring{border-radius:50%;box-shadow:inset 0 0 0 4px transparent,inset 0 0 0 5.5px currentColor}
    .dpm-panel .dpm-legend-mark.edge{
      height:2px;
      margin-top:12px;
      border:0;
      border-radius:999px;
      background:currentColor;
    }
    .dpm-panel .dpm-legend-mark.edge::before,.dpm-panel .dpm-legend-mark.edge::after{
      content:"";
      position:absolute;
      top:50%;
      width:7px;
      height:7px;
      border-radius:50%;
      background:currentColor;
      transform:translateY(-50%);
    }
    .dpm-panel .dpm-legend-mark.edge::before{left:-2px}
    .dpm-panel .dpm-legend-mark.edge::after{right:-2px}
    .dpm-panel .dpm-legend-copy{display:grid;gap:3px;min-width:0}
    .dpm-panel .dpm-legend-copy strong{font-weight:650}
    .dpm-panel .dpm-legend-copy span{color:var(--dpm-secondary);font-size:12.5px;line-height:1.6}
    .dpm-panel .dpm-guide-card{display:grid;gap:8px;min-width:0;align-content:start}
    .dpm-panel .dpm-guide-card p{color:var(--dpm-secondary);font-size:13.5px;line-height:1.72}
    .dpm-panel .dpm-guide-card ul{display:grid;gap:6px;margin:0;padding-left:18px;color:var(--dpm-secondary);font-size:13.5px;line-height:1.68}
    .dpm-panel .dpm-guide-card li{overflow-wrap:anywhere}
    .dpm-panel .dpm-loading{display:grid;gap:10px;min-width:0}
    .dpm-panel .dpm-loading-bar{height:10px;border-radius:999px;background:var(--dpm-soft-strong)}
    .dpm-panel button:focus-visible,.dpm-panel a:focus-visible,.dpm-panel input:focus-visible,.dpm-panel textarea:focus-visible,.dpm-panel select:focus-visible,.dpm-panel summary:focus-visible{
      outline:2px solid var(--dsw-alias-label-primary,Highlight);
      outline-offset:2px;
    }
    @container dpm (min-width:860px){
      .dpm-panel .dpm-role-layout{grid-template-columns:minmax(0,1.12fr) minmax(0,.88fr);align-items:stretch}
      .dpm-panel .dpm-toggle-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
      .dpm-panel .dpm-source-grid{grid-template-columns:minmax(0,.8fr) minmax(0,1.2fr);align-items:end}
      .dpm-panel .dpm-source-grid.is-single{grid-template-columns:minmax(0,.8fr) minmax(0,1.2fr)}
      .dpm-panel .dpm-stat-grid{grid-template-columns:repeat(4,minmax(0,1fr))}
      .dpm-panel .dpm-mini-stats{grid-template-columns:repeat(5,minmax(0,1fr))}
      .dpm-panel .dpm-legend-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
      .dpm-panel .dpm-guide-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
      .dpm-panel .dpm-guide-card.dpm-wide{grid-column:1/-1}
      .dpm-panel .dpm-url-row{grid-template-columns:minmax(0,1fr) auto;align-items:end}
    }
    @container dpm (max-width:719px){
      .dpm-panel .dpm-shell{padding:16px 14px 28px}
      .dpm-panel h2{font-size:21px}
      .dpm-panel .dpm-card{padding:14px;border-radius:14px}
      .dpm-panel .dpm-tabs{width:100%}
      .dpm-panel .dpm-tabs button{padding:8px 8px}
      .dpm-panel .dpm-card-head{display:grid}
      .dpm-panel .dpm-actions>.dpm-btn,.dpm-panel .dpm-actions>a.dpm-btn{flex:1 1 140px}
      .dpm-panel textarea{padding:12px 13px}
    }
    @container dpm (max-width:420px){
      .dpm-panel .dpm-shell{padding:14px 10px 24px}
      .dpm-panel .dpm-card{padding:12px}
      .dpm-panel .dpm-tabs button{font-size:13px}
      .dpm-panel .dpm-stat-value{font-size:19px}
    }

  `;

  const basisStyles = `
    .dpm-basis{position:relative;display:inline-flex;min-width:0}
    .dpm-basis *{box-sizing:border-box}
    .dpm-basis .dpm-basis-trigger,.dpm-basis .dpm-basis-btn{
      font:inherit;
      color:var(--dsw-alias-label-primary,CanvasText);
      border:1px solid var(--dsw-alias-border-primary,#8886);
      border-radius:9px;
      background:var(--dsw-alias-bg-base,Canvas);
      cursor:pointer;
    }
    .dpm-basis .dpm-basis-trigger{padding:6px 11px}
    .dpm-basis .dpm-basis-btn{padding:5px 10px;line-height:1.45}
    .dpm-basis .dpm-basis-btn:hover:not(:disabled),.dpm-basis .dpm-basis-trigger:hover{background:color-mix(in srgb,var(--dsw-alias-label-primary,CanvasText) 7%,transparent)}
    .dpm-basis .dpm-basis-btn:disabled{cursor:not-allowed;opacity:.52}
    .dpm-basis .dpm-basis-trigger:focus-visible,.dpm-basis .dpm-basis-btn:focus-visible{outline:2px solid var(--dsw-alias-label-primary,Highlight);outline-offset:2px}
    .dpm-basis-dialog{
      width:min(680px,calc(100vw - 28px));
      max-height:min(78vh,760px);
      margin:auto;
      padding:0;
      overflow:hidden;
      color:var(--dsw-alias-label-primary,CanvasText);
      background:var(--dsw-alias-bg-base,Canvas);
      border:1px solid var(--dsw-alias-border-primary,#8886);
      border-radius:16px;
      box-shadow:0 24px 80px color-mix(in srgb,#000 34%,transparent);
      white-space:normal;
    }
    .dpm-basis-dialog::backdrop{background:color-mix(in srgb,#000 42%,transparent);backdrop-filter:blur(2px)}
    .dpm-basis-dialog .dpm-basis-head{
      position:sticky;
      top:0;
      z-index:1;
      display:flex;
      align-items:center;
      justify-content:space-between;
      gap:12px;
      padding:15px 17px;
      border-bottom:1px solid var(--dsw-alias-border-primary,#8886);
      background:var(--dsw-alias-bg-base,Canvas);
    }
    .dpm-basis-dialog .dpm-basis-head strong{font-size:15px}
    .dpm-basis-dialog .dpm-basis-body{display:grid;gap:12px;padding:16px 17px 18px;overflow-y:auto;max-height:calc(min(78vh,760px) - 58px)}
    .dpm-basis-dialog .dpm-basis-status{color:var(--dsw-alias-label-secondary,color-mix(in srgb,CanvasText 66%,transparent));font-size:13px}
    .dpm-basis-dialog .dpm-basis-error{color:var(--dsw-alias-status-error,#c2413b);font-size:13px}
    .dpm-basis-dialog .dpm-basis-item{
      display:grid;
      gap:8px;
      padding:13px;
      border:1px solid var(--dsw-alias-border-primary,#8886);
      border-radius:12px;
      background:color-mix(in srgb,var(--dsw-alias-label-primary,CanvasText) 4%,transparent);
    }
    .dpm-basis-dialog .dpm-basis-item-title{font-size:13px;font-weight:700}
    .dpm-basis-dialog .dpm-basis-quote{font-size:13.5px;line-height:1.7;overflow-wrap:anywhere}
    .dpm-basis-dialog .dpm-basis-interpretation{color:var(--dsw-alias-label-secondary,color-mix(in srgb,CanvasText 66%,transparent));font-size:13px;line-height:1.65;overflow-wrap:anywhere}
    .dpm-basis-dialog .dpm-basis-actions{display:flex;flex-wrap:wrap;gap:8px}
    .dpm-basis-dialog .dpm-basis-summary{display:grid;gap:5px;color:var(--dsw-alias-label-secondary,color-mix(in srgb,CanvasText 66%,transparent));font-size:13px}
  `;

  async function request(path: string, data?: any, signal?: AbortSignal) {
    const res = await fetch(new URL("api/persona-memory/" + path, document.baseURI), {
      method:data === undefined ? "GET" : "POST",
      credentials:"same-origin",
      cache:"no-store",
      signal,
      ...(data === undefined ? {} : {headers:{"Content-Type":"application/json"}, body:JSON.stringify(data)}),
    });
    let value: any;
    try { value = await res.json(); }
    catch { throw new Error("设置服务没有响应，请检查插件是否已加载。"); }
    if (!res.ok) throw new Error(value?.error || "请求未完成，请重试。");
    return value;
  }

  const btn = (text: string, props: any = {}) => h("button", {
    type:"button",
    ...props,
    className:["dpm-btn",props.className].filter(Boolean).join(" "),
  }, text);

  const field = (name: string, control: any, hint?: string) => h("label", {className:"dpm-field"},
    h("span", null, name),
    React.cloneElement(control, {"aria-label":name}),
    hint ? h("small", null, hint) : null,
  );

  const option = (value: string, label: string) => h("option", {value, key:value}, label);

  const message = (value: string, error=false) => value
    ? h("p", {role:error ? "alert" : "status", className:error ? "dpm-error" : "dpm-muted"}, value)
    : null;

  const statusText = (status: any) => typeof status === "string" ? status : status?.message || "";
  const count = (value: any) => typeof value === "number" && Number.isFinite(value) ? String(value) : "—";
  const ratio = (value: any, total: any) => {
    const current = typeof value === "number" && Number.isFinite(value) ? value : 0;
    const maximum = typeof total === "number" && Number.isFinite(total) ? total : 0;
    return maximum > 0 ? Math.max(0, Math.min(100, current / maximum * 100)) : 0;
  };

  const localTime = (iso: string) => {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "";
    const pad = (n: number) => String(n).padStart(2, "0");
    return date.getFullYear()+"-"+pad(date.getMonth()+1)+"-"+pad(date.getDate())+"T"+pad(date.getHours())+":"+pad(date.getMinutes());
  };

  let uiWorkspace: any;

  const VISUALIZER_STORAGE_KEY = "longtemps-dsh/visualizer-url-v1";
  const DEFAULT_VISUALIZER_URL = "http://127.0.0.1:18765";

  function validateLocalVisualizerUrl(raw: string): string | null {
    let url: URL;
    try { url = new URL(raw.trim()); }
    catch { return null; }
    if (url.protocol !== "http:") return null;
    if (url.hostname !== "127.0.0.1" && url.hostname !== "localhost") return null;
    if (url.username || url.password) return null;
    return url.href;
  }

  function MemoryNavIcon() {
    return h("svg", {
      width:18,
      height:18,
      viewBox:"0 0 18 18",
      fill:"none",
      stroke:"currentColor",
      strokeWidth:1.7,
      strokeLinecap:"round",
      strokeLinejoin:"round",
      "aria-hidden":true,
      focusable:"false",
    },
      h("circle", {cx:9, cy:3.2, r:1.7}),
      h("circle", {cx:3.7, cy:12.7, r:1.7}),
      h("circle", {cx:14.3, cy:12.7, r:1.7}),
      h("path", {d:"M8.1 4.6 4.7 11.2M9.9 4.6l3.4 6.6M5.5 12.7h7"}),
    );
  }

  function Settings({onDirty, onQueue}: any) {
    const [draft, setDraft] = useState<any>(null);
    const [status, setStatus] = useState("");
    const [info, setInfo] = useState("");
    const [queue, setQueue] = useState<any>(null);
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);
    const [dirty, setDirty] = useState(false);
    const active = useRef(0);

    useEffect(() => {
      onDirty?.(dirty);
      return () => onDirty?.(false);
    }, [dirty]);

    function publishQueue(value: any) {
      if (!value) return;
      setQueue(value);
      onQueue?.(value);
    }

    function accept(value: any) {
      setDraft({
        enabled:value.enabled,
        eggEnabled:value.eggEnabled,
        privacyMode:value.privacyMode===true,
        autoConsolidate:value.autoConsolidate!==false,
        localOnlyMode:value.localOnlyMode===true,
        allowHostTools:value.allowHostTools ?? true,
        source:value.source || "text",
        text:value.text || "",
        path:value.path || "",
        version:value.version,
        roleId:value.roleId,
      });
      setStatus(statusText(value.status));
      publishQueue(value.queue);
      setDirty(false);
    }

    async function read(replace: boolean) {
      const turn = ++active.current;
      setBusy(true);
      setError("");
      setInfo("");
      try {
        const latest = await request("settings");
        if (turn !== active.current) return;
        if (replace || !dirty) accept(latest);
        else {
          setStatus(statusText(latest.status));
          publishQueue(latest.queue);
        }
      } catch (cause: any) {
        if (turn === active.current) setError(cause.message);
      } finally {
        if (turn === active.current) setBusy(false);
      }
    }

    useEffect(() => {
      void read(true);
      return () => { active.current++; };
    }, []);

    function change(key: string, value: any) {
      setDraft((previous: any) => ({...previous, [key]:value}));
      setDirty(true);
      setInfo("");
    }

    async function save(e: any, reloadFile=false) {
      e.preventDefault();
      const turn = ++active.current;
      setBusy(true);
      setError("");
      setInfo("");
      try {
        const value = await request("settings", reloadFile ? {...draft, reloadFile:true} : draft);
        if (turn !== active.current) return;
        accept(value);
        setInfo(reloadFile ? "已重新读取文件并保存。" : "设置已保存。");
      } catch (cause: any) {
        if (turn === active.current) setError(cause.message);
      } finally {
        if (turn === active.current) setBusy(false);
      }
    }

    const toggle = (name: string, description: string, value: boolean, onChange: any, disabled=false) => h("label", {className:"dpm-toggle"},
      h("input", {
        type:"checkbox",
        checked:value,disabled,
        onChange:(e: any) => onChange(e.target.checked),
      }),
      h("span", {className:"dpm-toggle-copy"},
        h("strong", null, name),
        h("span", null, description),
      ),
    );

    if (!draft) return h("section", {className:"dpm-card dpm-loading", "aria-label":"人设与记忆设置"},
      h("div", {className:"dpm-card-head"},
        h("div", null, h("h3", null, "人设与记忆设置"), h("p", {className:"dpm-muted"}, "正在读取当前角色的已保存设置。")),
      ),
      error ? h("p", {className:"dpm-notice", role:"alert"}, error) : h("div", {className:"dpm-loading-bar"}),
      error && h("div", {className:"dpm-actions"}, btn("重新读取", {onClick:() => read(true)})),
    );

    const progress = ratio(queue?.processed, queue?.total);
    const editorTitle = draft.source === "file" ? "文件内容预览" : "初始人设";
    const editorHint = draft.source === "file"
      ? "内容由本机文件导入；修改原文件后，点击「重新从文件导入」。"
      : "建议先写姓名与身份，再写说话方式、对用户的称呼和长期边界。";

    return h("form", {onSubmit:save, className:"dpm-card dpm-stack", "aria-label":"人设与记忆设置"},
      h("div", {className:"dpm-card-head"},
        h("div", null,
          h("h3", null, "人设与记忆设置"),
          h("p", {className:"dpm-muted"}, "控制当前角色的人设发布、记忆读写与彩蛋入口；修改后需要保存才会生效。"),
        ),
        dirty ? h("span", {className:"dpm-pill", role:"status"}, "有未保存修改") : h("span", {className:"dpm-pill"}, "已保存"),
      ),
      h("fieldset", {disabled:busy, className:"dpm-fieldset"},
        h("div", {className:"dpm-toggle-grid"},
          toggle("启用人设与记忆", "启用角色扮演、逐字记忆整理、长期约定与跨对话关联。", draft.enabled, (value: boolean) => change("enabled", value)),
          toggle("隐私模式", "对所有角色生效。仅将当轮输入交给可信本地模型，暂停记忆和后台任务。", draft.privacyMode, (v:boolean)=>change("privacyMode",v)),
          toggle("自动整理记忆", "为当前角色自动整理已保存的聊天。关闭后仍可手动整理。", draft.autoConsolidate, (v:boolean)=>change("autoConsolidate",v)),
          toggle("仅使用本地模型", "当前角色仅使用本地模型和记忆工具。", draft.localOnlyMode, (v:boolean)=>change("localOnlyMode",v)),
          toggle("允许使用宿主联网与其他工具（外网隔离）", draft.localOnlyMode ? "仅使用本地模型时已阻止宿主工具。" : "工具原文单独保存，不计入个人经历。",
            !draft.localOnlyMode && draft.allowHostTools, (v:boolean)=>change("allowHostTools",v), draft.localOnlyMode),
          toggle("启用记忆彩蛋", "允许通过 /egg 与 /dream 进入独立保存的记忆彩蛋会话。", draft.eggEnabled, (value: boolean) => change("eggEnabled", value)),
        ),
        h("div", {className:"dpm-source-grid" + (draft.source === "file" ? "" : " is-single")},
          field("初始人设来源", h("select", {
            value:draft.source,
            onChange:(e: any) => change("source", e.target.value),
          }, option("text", "手动输入"), option("file", "本机文件路径"))),
          draft.source === "file"
            ? field("人设文件路径", h("input", {
                type:"text",
                value:draft.path,
                placeholder:"例如 F:\\角色资料\\初始人设.md",
                onChange:(e: any) => change("path", e.target.value),
              }), "请填写 DSH 所在电脑上的 UTF-8 文本或 Markdown 文件完整路径。")
            : h("p", {className:"dpm-muted"}, "人设会复制到本机手稿；保存后可用于新对话和后续记忆整理。"),
        ),
        h("label", {className:"dpm-editor"},
          h("span", {className:"dpm-editor-head"},
            h("span", null, editorTitle),
            h("small", null, editorHint),
          ),
          h("textarea", {
            value:draft.text,
            rows:12,
            readOnly:draft.source === "file",
            "aria-label":editorTitle,
            placeholder:"例如：我叫云禾，是镇上的图书管理员。说话慢，喜欢先听对方讲完。",
            onChange:(e: any) => change("text", e.target.value),
          }),
        ),
        h("div", {className:"dpm-actions"},
          btn(busy ? "处理中…" : "保存设置", {type:"submit", className:"dpm-primary", disabled:!dirty}),
          draft.source === "file" && btn("重新从文件导入", {onClick:(e: any) => save(e, true), disabled:!draft.path.trim()}),
          btn("刷新状态", {onClick:() => read(false)}),
          error && btn("重新载入已保存设置", {onClick:() => read(true)}),
        ),
      ),
      queue && h("section", {className:"dpm-section", "aria-label":"整理进度"},
        h("div", {className:"dpm-progress"},
          h("div", {className:"dpm-progress-line"},
            h("strong", null, "记忆整理进度"),
            h("span", null, count(queue.processed)+" / "+count(queue.total)+" 轮 · "+Math.round(progress)+"%"),
          ),
          h("div", {className:"dpm-progress-track", role:"progressbar", "aria-label":"已整理轮数", "aria-valuemin":0, "aria-valuemax":100, "aria-valuenow":Math.round(progress)},
            h("div", {className:"dpm-progress-bar", style:{width:progress+"%"}}),
          ),
        ),
        h("div", {className:"dpm-mini-stats"},
          h("div", {className:"dpm-stat"}, h("span", {className:"dpm-stat-label"}, "已整理 / 总轮数"), h("strong", {className:"dpm-stat-value"}, count(queue.processed)+" / "+count(queue.total))),
          h("div", {className:"dpm-stat"}, h("span", {className:"dpm-stat-label"}, "待整理"), h("strong", {className:"dpm-stat-value"}, count(queue.pending))),
          h("div", {className:"dpm-stat"}, h("span", {className:"dpm-stat-label"}, "校验隔离"), h("strong", {className:"dpm-stat-value"}, count(queue.quarantined))),
          h("div", {className:"dpm-stat"}, h("span", {className:"dpm-stat-label"}, "活跃长期记忆"), h("strong", {className:"dpm-stat-value"}, count(queue.long_term))),
          h("div", {className:"dpm-stat"}, h("span", {className:"dpm-stat-label"}, "引用原话轮数"), h("strong", {className:"dpm-stat-value"}, count(queue.linked_rounds))),
        ),
        queue.pending_exports ? h("p", {className:"dpm-muted"}, "另有 "+count(queue.pending_exports)+" 项内容等待写入文件。") : null,
      ),
      message(info),
      message(status),
      message(error, true),
    );
  }

  function StarGraph({roleId}:any) {
    const [graph,setGraph]=useState<any>(null);
    const [error,setError]=useState("");
    const [revision,reload]=useState(0);
    useEffect(()=>{
      const controller=new AbortController();
      setGraph(null); setError("");
      request("star-graph",roleId ? {roleId} : undefined,controller.signal)
        .then(value=>{ if (!controller.signal.aborted) setGraph(value); })
        .catch(cause=>{ if (!controller.signal.aborted) setError(cause.message); });
      return ()=>controller.abort();
    },[roleId,revision]);
    const nodes=graph?.nodes ?? [];
    const events=nodes.filter((n:any)=>n.kind==="event");
    const hubs=nodes.filter((n:any)=>n.kind!=="event");
    const layer=(title:string,rows:any[])=>h("div",null,h("h4",null,title+" · "+rows.length),
      rows.length>0 && h("ul",null,...rows.map(n=>h("li",{key:JSON.stringify([n.kind,n.key])},n.label))));
    return h("section",{className:"dpm-card dpm-stack","aria-label":"只读星图"},
      h("div",{className:"dpm-card-head"},h("div",null,h("h3",null,"只读星图"),
        h("p",{className:"dpm-muted"},"按当前角色的读取权限展示事件和关联线索。")),
        btn("刷新星图",{onClick:()=>{setGraph(null);setError("");reload(revision+1);}})),
      error ? h("p",{role:"alert"},error) : !graph ? h("p",{role:"status"},"正在读取星图…") :
      nodes.length ? h(React.Fragment,null,h("p",null,nodes.length+" 个节点 · "+graph.links.length+" 条连边"),
        h("div",{className:"dpm-toggle-grid"},layer("事件",events),layer("枢纽",hubs))) :
      h("p",{className:"dpm-muted"},"当前角色暂无可展示的记忆节点。"));
  }

  function MemoryGraph({initialQueue,roleId}: any) {
    const [rawUrl, setRawUrl] = useState(() => {
      try { return localStorage.getItem(VISUALIZER_STORAGE_KEY) || DEFAULT_VISUALIZER_URL; }
      catch { return DEFAULT_VISUALIZER_URL; }
    });
    const [queue, setQueue] = useState<any>(initialQueue || null);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const [copied, setCopied] = useState("");
    const [copyNote, setCopyNote] = useState("");
    const active = useRef(0);
    const copyTimer = useRef<any>(null);

    const validUrl = validateLocalVisualizerUrl(rawUrl);
    const commandPort = (() => {
      try { return new URL(validUrl || DEFAULT_VISUALIZER_URL).port || "18765"; }
      catch { return "18765"; }
    })();
    const launchCommand = "python visualizer/server.py --port "+commandPort;

    async function refresh() {
      const turn = ++active.current;
      setBusy(true);
      setError("");
      try {
        const value = await request("settings");
        if (turn !== active.current) return;
        setQueue(value.queue || null);
      } catch (cause: any) {
        if (turn === active.current) setError(cause.message);
      } finally {
        if (turn === active.current) setBusy(false);
      }
    }

    useEffect(() => {
      void refresh();
      return () => {
        active.current++;
        if (copyTimer.current) clearTimeout(copyTimer.current);
      };
    }, []);

    function updateUrl(value: string) {
      setRawUrl(value);
      try { localStorage.setItem(VISUALIZER_STORAGE_KEY, value); }
      catch { /* 浏览器禁用本地存储时仍允许本次使用。 */ }
    }

    function legacyCopy(text: string) {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      area.style.pointerEvents = "none";
      document.body.appendChild(area);
      area.select();
      let ok = false;
      try { ok = document.execCommand("copy"); }
      catch { ok = false; }
      area.remove();
      return ok;
    }

    async function copy(text: string, key: string, success: string) {
      setCopyNote("");
      let ok = false;
      let fallback = false;
      try {
        if (navigator.clipboard?.writeText) {
          await navigator.clipboard.writeText(text);
          ok = true;
        } else {
          fallback = true;
          ok = legacyCopy(text);
        }
      } catch {
        fallback = true;
        ok = legacyCopy(text);
      }
      if (!ok) {
        setCopyNote("复制失败，请手动选中上方内容复制。");
        return;
      }
      setCopied(key);
      setCopyNote(fallback ? success+"（浏览器不支持直接复制，已使用兼容方式。）" : success);
      if (copyTimer.current) clearTimeout(copyTimer.current);
      copyTimer.current = setTimeout(() => {
        setCopied("");
        setCopyNote("");
      }, 2000);
    }

    const progress = ratio(queue?.processed, queue?.total);

    return h("div", {className:"dpm-stack"},
      h(StarGraph,{roleId}),
      h("section", {className:"dpm-card dpm-stack", "aria-label":"打开本地记忆网"},
        h("div", {className:"dpm-card-head"},
          h("div", null,
            h("h3", null, "本地只读记忆网"),
            h("p", {className:"dpm-muted"}, "在浏览器中打开 Longtemps 的本地图谱，查看记忆节点、原话来源、关系连边与检索回放；不会修改记忆库。"),
          ),
          h("span", {className:"dpm-pill"}, validUrl ? "本地地址有效" : "地址需要修正"),
        ),
        h("div", {className:"dpm-url-row"},
          field("记忆网地址", h("input", {
            type:"text",
            inputMode:"url",
            spellCheck:false,
            value:rawUrl,
            placeholder:DEFAULT_VISUALIZER_URL,
            onChange:(e: any) => updateUrl(e.target.value),
          }), "仅允许 http://127.0.0.1 或 http://localhost，端口和本机路径可以调整。"),
          h("div", {className:"dpm-actions"},
            validUrl
              ? h("a", {
                  className:"dpm-btn dpm-primary",
                  href:validUrl,
                  target:"_blank",
                  rel:"noopener noreferrer",
                }, "打开记忆网 ↗")
              : btn("打开记忆网 ↗", {className:"dpm-primary", disabled:true, "aria-describedby":"dpm-visualizer-url-error"}),
          ),
        ),
        !validUrl && h("p", {id:"dpm-visualizer-url-error", className:"dpm-notice", role:"alert"},
          "地址无效：仅允许 http://127.0.0.1 或 http://localhost 开头的本地地址，外部网站、javascript: 和带登录信息的地址均已阻止。",
        ),
        h("div", {className:"dpm-actions"},
          btn(copied === "url" ? "已复制地址" : "复制地址", {
            disabled:!validUrl,
            onClick:() => validUrl && copy(validUrl, "url", "记忆网地址已复制。"),
          }),
          btn("恢复默认", {onClick:() => updateUrl(DEFAULT_VISUALIZER_URL)}),
        ),
        h("div", {className:"dpm-section"},
          h("p", {className:"dpm-muted"}, "如果页面打不开，请在 Longtemps 仓库目录启动只读记忆网服务。新用户可以直接复制下面的命令："),
          h("code", {className:"dpm-command"}, launchCommand),
          h("div", {className:"dpm-actions"},
            btn(copied === "command" ? "已复制命令" : "复制启动命令", {
              onClick:() => copy(launchCommand, "command", "启动命令已复制。"),
            }),
          ),
          copyNote && h("p", {className:copied ? "dpm-success" : "dpm-notice", role:"status"}, copyNote),
        ),
      ),
      h("section", {className:"dpm-card dpm-stack", "aria-label":"当前记忆库状态"},
        h("div", {className:"dpm-card-head"},
          h("div", null,
            h("h3", null, "当前记忆库状态"),
            h("p", {className:"dpm-muted"}, "数据来自当前角色的设置状态；整理任务在后台继续，切到本页时会自动读取。"),
          ),
          btn(busy ? "刷新中…" : "刷新状态", {disabled:busy, onClick:refresh}),
        ),
        error && h("p", {className:"dpm-notice", role:"alert"}, error),
        h("div", {className:"dpm-stat-grid"},
          h("div", {className:"dpm-stat"},
            h("span", {className:"dpm-stat-label"}, "活跃长期记忆数"),
            h("strong", {className:"dpm-stat-value"}, count(queue?.long_term)),
            h("span", {className:"dpm-stat-note"}, "当前可参与检索与回复"),
          ),
          h("div", {className:"dpm-stat"},
            h("span", {className:"dpm-stat-label"}, "引用原话轮数"),
            h("strong", {className:"dpm-stat-value"}, count(queue?.linked_rounds)),
            h("span", {className:"dpm-stat-note"}, "已有长期记忆关联真实原话"),
          ),
          h("div", {className:"dpm-stat"},
            h("span", {className:"dpm-stat-label"}, "已整理 / 总轮数"),
            h("strong", {className:"dpm-stat-value"}, count(queue?.processed)+" / "+count(queue?.total)),
            h("span", {className:"dpm-stat-note"}, queue ? Math.round(progress)+"% 已完成" : "等待读取"),
          ),
          h("div", {className:"dpm-stat"},
            h("span", {className:"dpm-stat-label"}, "待整理 / 隔离数"),
            h("strong", {className:"dpm-stat-value"}, count(queue?.pending)+" / "+count(queue?.quarantined)),
            h("span", {className:"dpm-stat-note"}, "待处理 / 校验未通过"),
          ),
        ),
        queue && h("div", {className:"dpm-progress"},
          h("div", {className:"dpm-progress-line"},
            h("strong", null, "整理完成度"),
            h("span", null, count(queue.processed)+" / "+count(queue.total)+" 轮"),
          ),
          h("div", {className:"dpm-progress-track", role:"progressbar", "aria-label":"整理完成度", "aria-valuemin":0, "aria-valuemax":100, "aria-valuenow":Math.round(progress)},
            h("div", {className:"dpm-progress-bar", style:{width:progress+"%"}}),
          ),
        ),
      ),
      h("section", {className:"dpm-card dpm-stack", "aria-label":"记忆网图例与能力"},
        h("div", {className:"dpm-card-head"},
          h("div", null,
            h("h3", null, "记忆网图例与能力"),
            h("p", {className:"dpm-muted"}, "图谱把长期记忆、待核对条目、长期约定和原话来源放在同一张可追溯的网络里。"),
          ),
        ),
        h("div", {className:"dpm-legend-grid"},
          h("div", {className:"dpm-legend"},
            h("span", {className:"dpm-legend-mark core", "aria-hidden":true}),
            h("div", {className:"dpm-legend-copy"},
              h("strong", null, "绿卡 · 核心记忆"),
              h("span", null, "通过原话逐字核验的事实、偏好、经历与长期约定，可继续追溯到说话人和时间。"),
            ),
          ),
          h("div", {className:"dpm-legend"},
            h("span", {className:"dpm-legend-mark pending", "aria-hidden":true}),
            h("div", {className:"dpm-legend-copy"},
              h("strong", null, "黄卡 · 待核对"),
              h("span", null, "存在冲突、低置信度或需要复核的条目；确认前不会作为稳定事实使用。"),
            ),
          ),
          h("div", {className:"dpm-legend"},
            h("span", {className:"dpm-legend-mark ring", "aria-hidden":true}),
            h("div", {className:"dpm-legend-copy"},
              h("strong", null, "长期约定 · 双环节点"),
              h("span", null, "带作用域门控的边界与规则，只在聊到相关话题时触发，并保留例外条款。"),
            ),
          ),
          h("div", {className:"dpm-legend"},
            h("span", {className:"dpm-legend-mark edge", "aria-hidden":true}),
            h("div", {className:"dpm-legend-copy"},
              h("strong", null, "原话与关系边"),
              h("span", null, "点击节点可溯源到真实原话；关系边展示记忆之间如何合并、关联和互相支持。"),
            ),
          ),
        ),
        h("p", {className:"dpm-muted"}, "还可以使用只读检索回放，检查某次回答为什么选中这些记忆。记忆网只读取本机数据，不会写入或删除任何内容。"),
      ),
    );
  }

  function Guide() {
    const card = (title: string, intro: string, items: string[], wide=false) => h("section", {className:"dpm-card dpm-guide-card" + (wide ? " dpm-wide" : "")},
      h("h3", null, title),
      h("p", null, intro),
      h("ul", null, ...items.map((item, index) => h("li", {key:index}, item))),
    );

    return h("div", {className:"dpm-guide-grid"},
      card("快速上手与角色设定",
        "在左侧栏「更多 → 人设与记忆」完成当前角色配置；同一面板也可从插件列表的「配置」进入。",
        [
          "启用「人设与记忆」后，角色会按初始人设交流，并在聊天完成后自动整理记忆。",
          "可以直接输入人设，也可以选择「本机文件路径」，从 UTF-8 文本或 Markdown 文件导入。",
          "每个角色拥有各自的人设、聊天与记忆；切换角色不会把资料混在一起。",
          "危险操作中可以备份完整角色（含数据库）、打开角色文件夹，并在两次确认且输入角色名后永久删除。",
        ],
        true,
      ),
      card("逐字溯源与「记错了」纠错",
        "助手回复旁的「为什么提起这件事」会列出这条回答实际使用的依据。",
        [
          "每条依据可以核对项目、时间、说话人和真实原话；历史回复没有保存引用时会明确说明。",
          "发现内容不准确时，可点「这条依据记错了」或整条回复的「记错了」，让相关记忆降级待核对。",
          "长期记忆与关联记忆可以从聊天检索中隐藏；未聊完的计划可以选择「以后别主动提」。",
          "已经标记的操作可以分别撤销，重新恢复检索、主动提醒或原状态。",
        ],
      ),
      card("长期约定与热记忆门控",
        "长期边界、偏好和约定不会在每轮聊天中机械重复，而是在相关话题出现时按作用域触发。",
        [
          "长期约定保留适用范围和例外条款，避免把只在某个项目、某段关系或某类话题中成立的规则扩大解释。",
          "过敏、用药、危险行为等高危安全限制优先提醒，并尽量用清楚、克制的方式说明边界。",
          "尚未消散的近期互动会作为热记忆参与判断；长期记忆则根据来源、时间和相关性入选。",
          "关闭「启用人设与记忆」会暂停角色扮演和记忆读写，已保存的手稿与记忆不会因此丢失。",
        ],
      ),
      card("记忆网可视化",
        "在「记忆网」页可以一键打开本机只读图谱，也可以复制启动命令自行启动服务。",
        [
          "绿卡表示已经通过原话核验的核心记忆，黄卡表示存在冲突、低置信度或待复核的条目。",
          "双环节点表示带作用域门控的长期约定；关系边展示记忆之间的合并、关联和支持关系。",
          "点击节点可以回到真实原话与来源，使用只读检索回放可以检查某次回答的记忆入选过程。",
          "页面只允许打开 127.0.0.1 或 localhost 的本地 HTTP 地址，避免跳转到不受信任的外部页面。",
        ],
      ),
      card("附件、跨对话关联与情绪变化",
        "记忆不仅保存文字结论，也会保留原件、来源和形成结论时依据的原话。",
        [
          "在聊天输入框发送图片、录音或文件后，原件会保存到当前角色的「长期记忆/附件」，并留下链接、来源和批注。",
          "图片或视频静帧需要支持看图的模型补充图注；录音使用本机已就绪的语音识别服务，也可以附上同名字幕。",
          "可以先聊一家店，再在另一次对话补充后来发生的事；角色会依据来源跨对话、跨项目关联。",
          "情绪变化以原话和已有长期记忆为依据；没有新互动时，各项感受按半衰期自然淡去。",
        ],
      ),
      card("记忆彩蛋会话",
        "彩蛋会话用于和记忆馆或潜意识交流，实录单独保存，不参与普通聊天的主线记忆整理。",
        [
          "在原聊天输入 /egg 并发送，DSH 会打开「记忆彩蛋」；直接输入文字即可对话。",
          "已开启彩蛋时，可以在原聊天发送 /dream 加台词，答复会出现在彩蛋会话中。",
          "如果已经回到原聊天，再发送 /egg 会重新打开同一个彩蛋。",
          "在任一边发送 /egg exit 即可返回原聊天；彩蛋与主线记忆保持隔离。",
        ],
      ),
    );
  }

  function ReplyBasis({messageId, sessionId}: any) {
    const [open, setOpen] = useState(false);
    const [view, setView] = useState<any>(null);
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);
    const dialog = useRef<any>(null);

    useEffect(() => {
      setOpen(false);
      setView(null);
      setError("");
    }, [sessionId, messageId]);

    useEffect(() => {
      if (!open || !dialog.current || dialog.current.open) return;
      try { dialog.current.showModal(); }
      catch { /* 宿主不支持对话框时仍保留内容区域。 */ }
    }, [open]);

    if (!sessionId || /^egg[-_]/u.test(sessionId)) return null;

    async function load(action="read", target?: string, expected_version?: number) {
      setBusy(true);
      setError("");
      try {
        setView(await request("basis", {session:sessionId, message:messageId, action, target, expected_version}));
      } catch (cause: any) {
        setError(cause.message);
      } finally {
        setBusy(false);
      }
    }

    return h("span", {"data-persona-basis":true, className:"dpm-basis"},
      h("style", null, basisStyles),
      h("button", {
        type:"button",
        className:"dpm-basis-trigger",
        "aria-expanded":open,
        onClick:() => {
          setOpen(!open);
          if (!open) void load();
        },
      }, "为什么提起这件事"),
      open && h("dialog", {
        ref:dialog,
        className:"dpm-basis-dialog",
        onClose:() => setOpen(false),
        "aria-label":"回复依据",
        "aria-busy":busy,
      },
        h("div", {className:"dpm-basis-head"},
          h("strong", null, "回复依据"),
          h("button", {
            type:"button",
            className:"dpm-basis-btn",
            onClick:() => dialog.current?.close(),
          }, "关闭依据"),
        ),
        h("div", {className:"dpm-basis-body"},
          busy && h("span", {className:"dpm-basis-status", role:"status"}, "正在核对…"),
          error && h("span", {className:"dpm-basis-error", role:"alert"}, error),
          view && h("span", {className:"dpm-basis-summary"},
            ...view.items.map((item: any) => h("span", {key:item.target+item.ref, className:"dpm-basis-item"},
              h("strong", {className:"dpm-basis-item-title"}, item.kind+" · "+(item.project || "项目未登记")),
              item.unavailable
                ? h("span", {className:"dpm-basis-quote"}, "这条依据的原文当前不可查看。")
                : h("span", {className:"dpm-basis-quote"},
                    localTime(item.at).replace("T", " ")+" · "+
                    (item.speaker === "assistant" ? "角色说过" : item.speaker && item.speaker !== "user" ? "发言记录" : "你说过")+
                    "「"+item.quote+"」",
                  ),
              h("span", {className:"dpm-basis-interpretation"}, (item.interpretation || "")+" "),
              h("span", {className:"dpm-basis-actions"},
                h("button", {
                  type:"button",
                  className:"dpm-basis-btn",
                  disabled:busy || item.unavailable && !item.wrong,
                  onClick:() => load(item.wrong ? "unwrong" : "wrong", item.target, item.wrong_version),
                }, item.wrong ? "撤销依据待核对" : "这条依据记错了"),
                h("button", {
                  type:"button",
                  className:"dpm-basis-btn",
                  disabled:busy || item.unavailable && !item.muted,
                  onClick:() => load(item.muted ? "unmute" : "mute", item.target, item.mute_version),
                }, ["长期记忆", "关联记忆"].includes(item.kind)
                  ? (item.muted ? "恢复聊天检索" : "从聊天检索中隐藏")
                  : (item.muted ? "撤销不主动提起" : "以后别主动提")),
              ),
            )),
            !view.items.length && h("span", {className:"dpm-basis-status"},
              view.tracked ? "这条回复没有可核对的记忆引用。" : "这条历史回复没有保存可核对的引用。",
            ),
            typeof view.first_reply_ms === "number" && h("span", {className:"dpm-basis-status"},
              "本轮从准备到首字 "+view.first_reply_ms+" 毫秒",
            ),
            h("span", {className:"dpm-basis-actions"},
              h("button", {
                type:"button",
                className:"dpm-basis-btn",
                disabled:busy || !view.tracked,
                onClick:() => load(view.wrong ? "unwrong" : "wrong", undefined, view.wrong_version),
              }, view.wrong ? "撤销记错标记" : "记错了"),
            ),
          ),
        ),
      ),
    );
  }

  function RoleChooser({onRole, dirty}: any) {
    const [data, setData] = useState<any>(null);
    const [selected, select] = useState("");
    const [name, setName] = useState("");
    const [warning, setWarning] = useState<any>(null);
    const [stage, setStage] = useState(0);
    const [typed, setTyped] = useState("");
    const [backup, setBackup] = useState("");
    const [info, setInfo] = useState("");
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);

    function accept(value: any) {
      setData(value);
      select(value.active);
      onRole(value.active);
      setStage(0);
      setWarning(null);
      setTyped("");
      setBackup("");
    }

    useEffect(() => {
      const controller = new AbortController();
      request("roles", undefined, controller.signal)
        .then((value: any) => { if (!controller.signal.aborted) accept(value); })
        .catch((cause: any) => { if (!controller.signal.aborted) setError(cause.message); });
      return () => controller.abort();
    }, []);

    async function run(action: string) {
      if (busy) return;
      if (dirty && ["switch", "create", "delete"].includes(action)) {
        setError("角色设置有未保存的修改。请先保存或重新载入，再更换角色。");
        return;
      }
      setBusy(true);
      setError("");
      setInfo("");
      try {
        const input: any = {action, id:selected, revision:data?.revision};
        if (action === "create") input.name = name.trim();
        if (action === "delete") {
          input.name = typed;
          input.token = warning.token;
        }
        if (action === "openBackup") input.path = backup;
        if (["switch", "create", "delete"].includes(action)) {
          input.fromSessionId = uiWorkspace?.selection.getSnapshot()?.sessionId;
        }
        const value = await request("roles", input);
        if (action === "warn") {
          setWarning(value);
          setStage(1);
          setBackup("");
          setTyped("");
        } else if (action === "backup") {
          setBackup(value.path);
          setInfo("已保存这个角色的完整备份。");
        } else if (value.roles) {
          accept(value);
          setName("");
          if (value.sessionId) uiWorkspace?.openSession(value.sessionId);
          if (action !== "list") {
            setInfo(value.chatHint ?? (action === "delete" ? "角色资料与记忆已删除。" : "当前角色已更新。"));
          }
        }
      } catch (cause: any) {
        setError(cause.message);
      } finally {
        setBusy(false);
      }
    }

    function folderLink(path: string, action: string) {
      const pathUrl = "file:///"+path.replace(/\\/g, "/").replace(/^\//, "").split("/").map((part: string, index: number) =>
        index === 0 && /^[A-Za-z]:$/.test(part) ? part : encodeURIComponent(part),
      ).join("/");
      return h("a", {
        className:"dpm-path-link",
        href:pathUrl,
        onClick:(e: any) => {
          e.preventDefault();
          void run(action);
        },
      }, path);
    }

    function createRole() {
      const value = name.trim();
      if (!value) {
        setError("请输入新角色名称。");
        return;
      }
      if (Array.from(value).length > 60) {
        setError("角色名称不能超过 60 个字符。");
        return;
      }
      void run("create");
    }

    const picked = data?.roles.find((role: any) => role.id === selected);

    return h("section", {className:"dpm-card dpm-stack", "aria-label":"角色管理"},
      h("div", {className:"dpm-card-head"},
        h("div", null,
          h("h3", null, "角色管理"),
          h("p", {className:"dpm-muted"}, "每个角色独立保存人设、聊天和记忆。切换或删除前，请先处理未保存的人设修改。"),
        ),
        dirty ? h("span", {className:"dpm-pill", role:"status"}, "人设有未保存修改") : null,
      ),
      data ? h(React.Fragment, null,
        h("div", {className:"dpm-role-layout"},
          h("div", {className:"dpm-subcard"},
            field("选择角色", h("select", {
              value:selected,
              disabled:busy,
              onChange:(e: any) => {
                select(e.target.value);
                setWarning(null);
                setStage(0);
                setError("");
                setInfo("");
              },
            }, ...data.roles.map((role: any) => option(
              role.id,
              role.name+(role.deleting ? "（待完成删除）" : role.id === data.active ? "（当前）" : ""),
            )))),
            h("div", {className:"dpm-actions"},
              btn("切换到此角色", {
                className:"dpm-primary",
                disabled:busy || !picked || picked.deleting || selected === data.active,
                onClick:() => run("switch"),
              }),
              btn("刷新角色列表", {disabled:busy, onClick:() => run("list")}),
            ),
          ),
          h("div", {className:"dpm-subcard"},
            field("新角色名称", h("input", {
              value:name,
              maxLength:60,
              placeholder:"例如：云禾",
              onChange:(e: any) => setName(e.target.value),
              onKeyDown:(e: any) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  if (!busy && name.trim()) createRole();
                }
              },
            }), "名称不能为空，最多 60 个字符。"),
            h("div", {className:"dpm-actions"},
              btn("创建并切换", {
                disabled:busy || !name.trim(),
                onClick:createRole,
              }),
            ),
          ),
        ),
        h("details", null,
          h("summary", null, "危险操作（备份与删除角色）"),
          h("div", {className:"dpm-danger-box"},
            h("p", {className:"dpm-muted"}, "删除会清空所选角色的人设、文件和记忆。插件会要求两次确认，并校验输入的角色名。"),
            h("div", {className:"dpm-actions"},
              btn("删除所选角色", {
                className:"dpm-danger",
                disabled:busy || !picked,
                onClick:() => run("warn"),
              }),
            ),
            stage > 0 && warning && h("div", {className:"dpm-stack", role:"alert"},
              h("strong", null, stage === 1
                ? "删除「"+warning.name+"」将清空这个角色的全部记忆。"
                : "再次确认：删除「"+warning.name+"」后，将无法在插件里找回它的记忆和设定。"),
              h("p", null, "角色文件夹（点击打开）。请先备份需要保留的内容。"),
              folderLink(warning.path, "folder"),
              h("div", {className:"dpm-actions"},
                btn("备份完整角色（含数据库）", {disabled:busy, onClick:() => run("backup")}),
                backup && folderLink(backup, "openBackup"),
              ),
              stage === 2 && field("输入要删除的角色名", h("input", {
                value:typed,
                autoComplete:"off",
                placeholder:warning.name,
                onChange:(e: any) => setTyped(e.target.value),
              }), "必须与「"+warning.name+"」完全一致。"),
              h("div", {className:"dpm-actions"},
                btn("取消删除", {
                  disabled:busy,
                  onClick:() => {
                    setStage(0);
                    setWarning(null);
                  },
                }),
                stage === 1
                  ? btn("我已了解，继续删除", {disabled:busy, onClick:() => setStage(2)})
                  : btn("确认永久删除", {
                      className:"dpm-danger",
                      disabled:busy || typed !== warning.name,
                      onClick:() => run("delete"),
                    }),
              ),
            ),
          ),
        ),
      ) : h("div", {className:"dpm-loading"},
        error
          ? h("div", {className:"dpm-actions"}, btn("重新加载角色列表", {disabled:busy, onClick:() => run("list")}))
          : h("div", {className:"dpm-loading-bar"}),
      ),
      message(error, true),
      message(info),
    );
  }

  function Panel() {
    const [tab, setTab] = useState("settings");
    const [roleId, setRoleId] = useState("");
    const [dirty, setDirty] = useState(false);
    const [queue, setQueue] = useState<any>(null);
    const tabs = [["settings", "角色设置"], ["graph", "记忆网"], ["guide", "使用说明"]];

    return h("div", {className:"dpm-panel"},
      h("style", null, styles),
      h("div", {className:"dpm-shell"},
        h("header", {className:"dpm-header"},
          h("h2", null, "人设与记忆"),
          h("p", {className:"dpm-subtitle"}, "Longtemps · 逐字溯源长期记忆与人设引擎"),
        ),
        h("nav", {className:"dpm-tabs", role:"tablist", "aria-label":"人设与记忆页面"},
          ...tabs.map(([key, label]) => h("button", {
            type:"button",
            key,
            role:"tab",
            id:"dpm-tab-"+key,
            "aria-selected":tab === key,
            "aria-controls":"dpm-panel-"+key,
            onClick:() => setTab(key),
          }, label)),
        ),
        // Keep the form mounted so consulting the graph or guide preserves an unsaved draft.
        h("div", {
          hidden:tab !== "settings",
          className:"dpm-stack",
          role:"tabpanel",
          id:"dpm-panel-settings",
          "aria-labelledby":"dpm-tab-settings",
        },
          h(RoleChooser, {onRole:setRoleId, dirty}),
          h(Settings, {key:roleId, onDirty:setDirty, onQueue:setQueue}),
        ),
        tab === "graph" && h("div", {
          className:"dpm-stack",
          role:"tabpanel",
          id:"dpm-panel-graph",
          "aria-labelledby":"dpm-tab-graph",
        }, h(MemoryGraph, {key:roleId, roleId, initialQueue:queue})),
        tab === "guide" && h("div", {
          className:"dpm-stack",
          role:"tabpanel",
          id:"dpm-panel-guide",
          "aria-labelledby":"dpm-tab-guide",
        }, h(Guide)),
      ),
    );
  }

  function apply(ctx: any) {
    ctx.slots.inject("sidebar.panellist", () => ctx.slots.register(
      {name:"sidebar.panellist", id:"persona-memory", order:8, label:() => "人设与记忆"},
      MemoryNavIcon,
    ));
    ctx.slots.inject("main", () => ctx.slots.register(
      {name:"main", key:"persona-memory", inject:() => ({})},
      Panel,
    ));
    // Keep the plugin manager configuration entry so both routes render the same panel.
    ctx.slots.inject("plugins.bundle.config", () => ctx.slots.register(
      {name:"plugins.bundle.config", key:"longtemps-dsh"},
      Panel,
    ));
    ctx.slots.inject("conversation.chat.assistant-actions", () => ctx.slots.register(
      {
        name:"conversation.chat.assistant-actions",
        id:"persona-memory-basis",
        order:35,
        inject:(sessionId: string) => ({sessionId}),
      },
      ReplyBasis,
    ));
    // The generic slash card clips a long single-line reply and only expands multiline
    // results. Render the complete command response, including results saved before upgrade.
    ctx.slots.inject("conversation.chat.commandview", () => ctx.slots.register(
      {name:"conversation.chat.commandview", key:"dream"},
      ({node}: any) => h("div", {
        "data-persona-dream":true,
        role:node.outcome?.kind === "error" ? "alert" : undefined,
        style:{whiteSpace:"pre-wrap", overflowWrap:"anywhere", minWidth:0, maxWidth:"100%"},
      }, node.outcome?.text ?? "正在与记忆彩蛋对话…"),
    ));
    ctx.inject(["commandUi", "uiWorkspace"], (scope: any) => {
      const workspace = scope.uiWorkspace;
      uiWorkspace = workspace;
      scope.on("command/executed", (sid: string, name: string, result: any) => {
        if (result.kind !== "success" || workspace.selection.getSnapshot().sessionId !== sid) return;
        if (name !== "egg" && !(name === "dream" && !/^egg[-_]/u.test(sid))) return;
        // The native command result carries plain text. Only our navigation
        // receipts can select a local session; a model's reply is never parsed.
        const match = /^(?:彩蛋会话 (egg-[\da-f]{24})|返回原聊天 ([\p{L}\p{N}_.-]{1,128}))\n/u.exec(result.text ?? "");
        const target = match?.[1] ?? match?.[2];
        if (target && target !== sid) {
          // DSH settles the submitted draft in the promise chain following this
          // notification. Keep its conversation mounted through that commit.
          setTimeout(() => {
            if (workspace.selection.getSnapshot().sessionId === sid) workspace.openSession(target);
          }, 0);
        }
      });
      // Make a bare /egg or its menu item open immediately, while advertising
      // free-form command arguments so that "/egg exit" is also recognized.
      scope.commandUi.decorate({
        name:"egg",
        available:() => true,
        ui:{kind:"action", run:(session: any) => scope.commandUi.execute(session, "/egg")},
      });
    });
  }

  return {inject:["slots"], apply};
}});
