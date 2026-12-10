import"./chunk-O2XFH626.js";var C=`#version 300 es
in vec2 p; out vec2 vUv;
void main(){ vUv = p * .5 + .5; gl_Position = vec4(p, 0., 1.); }`,Y=`#version 300 es
precision highp float;
in vec2 vUv; out vec4 o;
uniform sampler2D uA, uDA, uB, uDB;
uniform vec2 uRes, uAspA, uAspB;     // canvas px, image aspect (w/h) packed in .x
uniform vec2 uMouse;                  // -1..1, smoothed
uniform float uMix, uTime, uDolly, uDrift, uDim, uBlur, uHaze, uFocusA, uFocusB, uStrength;
uniform vec3 uTint;

vec2 cover(vec2 uv, float imgAsp){
  float scr = uRes.x / uRes.y;
  vec2 s = scr > imgAsp ? vec2(1., imgAsp / scr) : vec2(scr / imgAsp, 1.);
  return (uv - .5) * s + .5;
}
float hash(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float noise(vec2 p){ vec2 i = floor(p), f = fract(p); f = f*f*(3.-2.*f);
  return mix(mix(hash(i), hash(i+vec2(1,0)), f.x), mix(hash(i+vec2(0,1)), hash(i+1.), f.x), f.y); }

// Parallax-correct lookup: iterate so the offset uses the depth at the displaced point.
vec2 parallax(sampler2D dTex, vec2 uv, float focus, out float d){
  vec2 cam = uMouse * vec2(.022, .016) * uStrength + vec2(0., uDrift);
  // a slight overscan so displaced edges never show the border
  uv = (uv - .5) * (.92 - uDolly * .06) + .5;
  vec2 q = uv;
  for (int i = 0; i < ITER; i++) {
    d = texture(dTex, q).r;
    float k = d - focus;
    // dolly: near pixels grow faster than far ones -> real camera push
    vec2 dz = (uv - .5) * uDolly * .16 * (d + .15);
    q = uv - cam * k - dz;
  }
  return q;
}

vec3 sampleImg(sampler2D t, vec2 uv, float blur){
  if (blur < .001) return texture(t, uv).rgb;
  vec3 c = vec3(0.); float w = 0.;
  for (int i = 0; i < TAPS; i++) {
    float a = float(i) * 2.39996;
    float r = sqrt(float(i) + .5) / sqrt(float(TAPS));
    vec2 o = vec2(cos(a), sin(a)) * r * blur * vec2(uRes.y / uRes.x, 1.) * .012;
    c += texture(t, uv + o).rgb; w += 1.;
  }
  return c / w;
}

vec3 shade(sampler2D t, sampler2D dt, vec2 uv0, float asp, float focus, out float d){
  vec2 uv = parallax(dt, cover(uv0, asp), focus, d);
  vec3 c = sampleImg(t, uv, uBlur * (0.35 + abs(d - focus)));
  // atmospheric perspective: distance hazes toward warm light
  c = mix(c, uTint, (1. - d) * uHaze);
  return c;
}

void main(){
  vec2 uv = vUv;
  float dA, dB;
  vec3 a = shade(uA, uDA, uv, uAspA.x, uFocusA, dA);
  vec3 col = a;
  if (uMix > 0.) {
    vec3 b = shade(uB, uDB, uv, uAspB.x, uFocusB, dB);
    // depth-ordered dissolve: the far plane of the new photo arrives first,
    // then the reveal sweeps forward with a soft, noisy edge
    float n = noise(uv * 6. + uTime * .2) * .25;
    float edge = (1. - dB) * .6 + n + uv.y * .15;
    float m = smoothstep(edge - .12, edge + .12, uMix * 1.55 - .2);
    col = mix(a, b, m);
    // light bloom on the dissolve front
    col += uTint * .35 * (1. - abs(m * 2. - 1.)) * step(.001, uMix) * (1. - uMix);
  }
  // grade: lifted blacks, warm highlights, gentle S curve
  col = pow(col, vec3(1.04));
  col = mix(col, col * col * (3. - 2. * col), .25);
  // vignette + dim
  vec2 v = uv - .5; v.x *= uRes.x / uRes.y;
  col *= 1. - dot(v, v) * .55;
  col *= 1. - uDim;
  // film grain (animated, luma-weighted)
  float g = hash(uv * uRes + fract(uTime * 13.) * 100.) - .5;
  col += g * .035 * (1. - uDim * .5);
  o = vec4(col, 1.);
}`;function L(i,d,l){let o=i.createShader(d);if(i.shaderSource(o,l),i.compileShader(o),!i.getShaderParameter(o,i.COMPILE_STATUS))throw new Error(i.getShaderInfoLog(o));return o}function z(i){return new Promise((d,l)=>{let o=new Image;o.decoding="async",o.onload=()=>d(o),o.onerror=()=>l(new Error("image "+i)),o.src=i})}function O(){let i=navigator.hardwareConcurrency||4,d=navigator.deviceMemory||4,l=matchMedia("(pointer: coarse)").matches;return i<=4||d<=3?"low":l?"mid":"high"}function V(i,{onFirstFrame:d,reduce:l=!1}={}){let o=O(),E={high:{iter:4,taps:12,dpr:1.75},mid:{iter:3,taps:8,dpr:1.5},low:{iter:2,taps:6,dpr:1}}[o],x=1,e=i.getContext("webgl2",{antialias:!1,alpha:!1,powerPreference:"high-performance"});if(!e)throw new Error("webgl2 unavailable");let f=e.createProgram();if(e.attachShader(f,L(e,e.VERTEX_SHADER,C)),e.attachShader(f,L(e,e.FRAGMENT_SHADER,Y.replace("precision highp float;",`precision highp float;
#define ITER ${E.iter}
#define TAPS ${E.taps}`))),e.linkProgram(f),!e.getProgramParameter(f,e.LINK_STATUS))throw new Error(e.getProgramInfoLog(f));e.useProgram(f);let N=e.createBuffer();e.bindBuffer(e.ARRAY_BUFFER,N),e.bufferData(e.ARRAY_BUFFER,new Float32Array([-1,-1,3,-1,-1,3]),e.STATIC_DRAW);let D=e.getAttribLocation(f,"p");e.enableVertexAttribArray(D),e.vertexAttribPointer(D,2,e.FLOAT,!1,0,0);let a={};for(let t of["uA","uDA","uB","uDB","uRes","uAspA","uAspB","uMouse","uMix","uTime","uDolly","uDrift","uDim","uBlur","uHaze","uFocusA","uFocusB","uStrength","uTint"])a[t]=e.getUniformLocation(f,t);e.uniform1i(a.uA,0),e.uniform1i(a.uDA,1),e.uniform1i(a.uB,2),e.uniform1i(a.uDB,3);let k=e.getParameter(e.MAX_TEXTURE_SIZE);function y(t,u){let n=e.createTexture();return e.bindTexture(e.TEXTURE_2D,n),e.pixelStorei(e.UNPACK_FLIP_Y_WEBGL,!0),e.texImage2D(e.TEXTURE_2D,0,e.RGBA,e.RGBA,e.UNSIGNED_BYTE,t),u&&e.generateMipmap(e.TEXTURE_2D),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_MIN_FILTER,u?e.LINEAR_MIPMAP_LINEAR:e.LINEAR),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_MAG_FILTER,e.LINEAR),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_WRAP_S,e.MIRRORED_REPEAT),e.texParameteri(e.TEXTURE_2D,e.TEXTURE_WRAP_T,e.MIRRORED_REPEAT),n}let p=new Map;function M(t){return p.has(t.id)||p.set(t.id,Promise.all([z(t.src),z(t.depth)]).then(([u,n])=>({photo:t,img:y(u,!0),depth:y(n,!1),asp:u.naturalWidth/u.naturalHeight}))),p.get(t.id)}let s=null,v=null,T=0,m=!1,_=0,r={mx:0,my:0,tx:0,ty:0,dolly:0,dollyT:0,drift:0,driftT:0,dim:.25,dimT:.25,blur:0,blurT:0,haze:.12,strength:1},A=16,S=0,U=!1,B=null,R=!0,w=0,P=!0,I=performance.now(),X=I,b=[1,.8,.58];function H(){let t=Math.min(window.devicePixelRatio||1,E.dpr)*x,u=Math.round(i.clientWidth*t),n=Math.round(i.clientHeight*t);(i.width!==u||i.height!==n)&&(i.width=u,i.height=n),e.viewport(0,0,u,n)}async function q(t){B=t.id;let u;try{u=await M(t)}catch(n){p.delete(t.id),console.warn(n.message);return}if(B===t.id){if(!s){s=u,c();return}s.photo.id===t.id&&!m||(m&&(s=v),v=u,T=0,m=!0,_=performance.now(),c())}}function G(t){w=0;let u=t-X,n=Math.min(.05,u/1e3);X=t,U&&u<200&&(A=A*.95+u*.05,++S>60&&A>30&&x>.5&&(x*=.8,S=0));let h=1-Math.pow(.0015,n);if(r.mx+=(r.tx-r.mx)*h*.9,r.my+=(r.ty-r.my)*h*.9,r.dolly+=(r.dollyT-r.dolly)*h,r.drift+=(r.driftT-r.drift)*h,r.dim+=(r.dimT-r.dim)*h,r.blur+=(r.blurT-r.blur)*h,m&&(T=Math.min(1,(t-_)/1600),T>=1&&(s=v,v=null,m=!1,T=0)),s){H(),e.activeTexture(e.TEXTURE0),e.bindTexture(e.TEXTURE_2D,s.img),e.activeTexture(e.TEXTURE1),e.bindTexture(e.TEXTURE_2D,s.depth);let g=v||s;e.activeTexture(e.TEXTURE2),e.bindTexture(e.TEXTURE_2D,g.img),e.activeTexture(e.TEXTURE3),e.bindTexture(e.TEXTURE_2D,g.depth),e.uniform2f(a.uRes,i.width,i.height),e.uniform2f(a.uAspA,s.asp,0),e.uniform2f(a.uAspB,g.asp,0),e.uniform1f(a.uFocusA,s.photo.focus??.5),e.uniform1f(a.uFocusB,g.photo.focus??.5),e.uniform2f(a.uMouse,r.mx,r.my),e.uniform1f(a.uMix,m?W(T):0),e.uniform1f(a.uTime,(t-I)/1e3),e.uniform1f(a.uDolly,r.dolly),e.uniform1f(a.uDrift,r.drift),e.uniform1f(a.uDim,r.dim),e.uniform1f(a.uBlur,r.blur),e.uniform1f(a.uHaze,r.haze),e.uniform1f(a.uStrength,r.strength),e.uniform3f(a.uTint,b[0],b[1],b[2]),e.drawArrays(e.TRIANGLES,0,3),P&&(P=!1,d?.())}let F=m||Math.abs(r.tx-r.mx)+Math.abs(r.ty-r.my)+Math.abs(r.dollyT-r.dolly)+Math.abs(r.driftT-r.drift)+Math.abs(r.dimT-r.dim)+Math.abs(r.blurT-r.blur)>5e-4;U=F,R&&(F?c():o!=="low"&&setTimeout(c,90))}let W=t=>t<.5?4*t*t*t:1-Math.pow(-2*t+2,3)/2;function c(){!w&&R&&(w=requestAnimationFrame(G))}return window.addEventListener("pointermove",t=>{l||t.pointerType==="touch"||(r.tx=t.clientX/innerWidth*2-1,r.ty=-(t.clientY/innerHeight*2-1),c())},{passive:!0}),window.addEventListener("deviceorientation",t=>{l||t.gamma==null||(r.tx=Math.max(-1,Math.min(1,t.gamma/25)),r.ty=Math.max(-1,Math.min(1,(t.beta-45)/25)),c())},{passive:!0}),window.addEventListener("resize",c),document.addEventListener("visibilitychange",()=>{R=!document.hidden,c()}),{show:q,preload:t=>M(t).catch(()=>{}),set(t){t.dolly!=null&&(r.dollyT=l?0:t.dolly),t.drift!=null&&(r.driftT=l?0:t.drift),t.dim!=null&&(r.dimT=t.dim),t.blur!=null&&(r.blurT=o==="low"?t.blur*.5:t.blur),t.haze!=null&&(r.haze=t.haze),t.strength!=null&&(r.strength=t.strength),c()},get maxTex(){return k},tier:o}}export{V as createStage,O as deviceTier};
