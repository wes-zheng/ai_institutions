importScripts("/mermaid.min.js");

mermaid.initialize({
  startOnLoad:false, securityLevel:"strict", imageLabels:false,
  maxTextSize:16000, maxEdges:150,
  theme:"base",
  themeVariables:{
    primaryColor:"#eaf6f1", primaryBorderColor:"#72aa9e", nodeTextColor:"#193b36",
    lineColor:"#51827a", textColor:"#263a36", edgeLabelBackground:"#ffffff",
    fontSize:"15px", radius:"8px"
  },
  flowchart:{useMaxWidth:false, nodeSpacing:26, rankSpacing:26, wrappingWidth:182, padding:10}
});

self.onmessage = async ({data}) => {
  try {
    const {svg} = await mermaid.render("diagram",data);
    self.postMessage(svg);
  } catch {
    self.postMessage(null);
  }
};
