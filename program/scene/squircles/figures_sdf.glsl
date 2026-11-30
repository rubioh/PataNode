#version 330 core
layout (location=0) out vec4 fragColor;

uniform vec2 iResolution;
uniform sampler2D figure_data;
uniform int figure_count;
uniform float frame_aspect;
uniform float figure_smooth;

// The drawn figures' exact signed distance field, evaluated in drawing order
// (an eraser cuts only what came before it). Rendered into the static field
// texture only when the figures change; Buffer A samples it every frame.
// Layout of figure_data: see pack_figures() in figures.py. All distances are
// in frame heights; the output is in map() units (7 per frame height).

#define DATA_WIDTH 1024
#define HEADER_TEXELS 3
#define FAR 1e3
#define MAP_UNITS 7.

vec4 fetch(int i){
    return texelFetch(figure_data, ivec2(i % DATA_WIDTH, i / DATA_WIDTH), 0);
}

float sdSegment(vec2 p, vec2 a, vec2 b){
    vec2 pa = p - a, ba = b - a;
    float h = clamp(dot(pa, ba)/max(dot(ba, ba), 1e-12), 0., 1.);
    return length(pa - ba*h);
}

float sdBox(vec2 p, vec2 b){
    vec2 q = abs(p) - b;
    return length(max(q, 0.)) + min(max(q.x, q.y), 0.);
}

// Polynomial smooth minimum, as the moving squircles merge with.
float smoothmin(float d1, float d2, float k)
{
    float h = clamp(0.5 + 0.5*(d2-d1)/k, 0.0, 1.0);
    return mix(d2, d1, h) - k*h*(1.0-h);
}

// Distance to an ellipse with semi-axes ab, by Newton iteration on the
// angle of the nearest point (Inigo Quilez): robust for circles and very
// thin ellipses alike, where the closed form loses precision in float.
float sdEllipse(vec2 p, vec2 ab){
    ab = max(ab, vec2(1e-6));
    p = abs(p);
    vec2 q = ab*(p - ab);
    float w = (q.x < q.y) ? 1.57079633 : 0.;
    for (int i = 0; i < 6; i++){
        vec2 cs = vec2(cos(w), sin(w));
        vec2 u = ab*cs;
        vec2 v = ab*vec2(-cs.y, cs.x);
        w += dot(p - u, v)/(dot(p - u, u) + dot(v, v));
    }
    float d = length(p - ab*vec2(cos(w), sin(w)));
    vec2 n = p/ab;
    return dot(n, n) > 1. ? d : -d;
}

float stroke(vec2 p, int start, int count, float width){
    float d = length(p - fetch(start).xy);
    for (int j = 1; j < count; j++)
        d = min(d, sdSegment(p, fetch(start + j - 1).xy, fetch(start + j).xy));
    return d - width*.5;
}

// Exact distance to a closed polygon, negative inside (Inigo Quilez).
float polygon(vec2 p, int start, int count){
    vec2 v0 = fetch(start).xy;
    float d = dot(p - v0, p - v0);
    float s = 1.;
    vec2 vj = fetch(start + count - 1).xy;
    for (int i = 0; i < count; i++){
        vec2 vi = fetch(start + i).xy;
        vec2 e = vj - vi;
        vec2 w = p - vi;
        vec2 b = w - e*clamp(dot(w, e)/max(dot(e, e), 1e-12), 0., 1.);
        d = min(d, dot(b, b));
        bvec3 c = bvec3(p.y >= vi.y, p.y < vj.y, e.x*w.y > e.y*w.x);
        if (all(c) || all(not(c))) s = -s;
        vj = vi;
    }
    return s*sqrt(d);
}

void main()
{
    vec2 uv = gl_FragCoord.xy/iResolution;
    // Pixel-proportional, y down like the stored figures.
    vec2 p = vec2(uv.x*frame_aspect, 1. - uv.y);
    int base = HEADER_TEXELS*figure_count;
    // Blend width between figures (and of eraser cuts), in frame heights.
    float k = max(figure_smooth, 1e-4)/MAP_UNITS;

    float d = FAR;
    for (int f = 0; f < figure_count; f++){
        vec4 h0 = fetch(HEADER_TEXELS*f);
        vec4 h1 = fetch(HEADER_TEXELS*f + 1);
        vec4 bb = fetch(HEADER_TEXELS*f + 2);
        bool erase = h0.y > .5;

        // Outside the figure's box, the distance to the box bounds the
        // figure's own from below: skip it where it cannot change the
        // result, smooth blend included. Inside the box (bound 0) nothing
        // is known, so it is always evaluated.
        float bound = length(max(max(bb.xy - p, p - bb.zw), 0.));
        if (bound > 0. && bound >= (erase ? -d : d) + k) continue;

        int kind = int(h0.x + .5);
        int start = base + int(h0.z + .5);
        int count = int(h0.w + .5);
        float fd;
        if (kind == 0){
            fd = stroke(p, start, count, h1.x);
        } else if (kind == 1){
            fd = polygon(p, start, count);
        } else {
            vec2 center = fetch(start).xy;
            vec2 half_size = fetch(start + 1).xy;
            float a = h1.y;
            // Into the figure's own frame: rotate by -angle.
            vec2 q = mat2(cos(a), -sin(a), sin(a), cos(a))*(p - center);
            fd = (kind == 2) ? sdBox(q, half_size) : sdEllipse(q, half_size);
        }
        // The first figure starts the field as is: blending it with FAR
        // would do nothing anyway, but costs precision.
        if (d >= FAR)
            d = erase ? FAR : fd;
        else
            d = erase ? -smoothmin(-d, fd, k) : smoothmin(d, fd, k);
    }

    fragColor = vec4(d >= FAR ? FAR : d*MAP_UNITS, 0., 0., 1.);
}
