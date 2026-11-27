#version 330 core
layout (location=0) out vec4 fragColor;

uniform vec2 iResolution;
uniform sampler2D iChannel0;
uniform sampler2D iChannel1;
uniform float t;
uniform float mode;
uniform float mode_b;
uniform float gap;
uniform float ease;
uniform float fade;
uniform float direction;
uniform float turns;
uniform float slices;
uniform float seed;
uniform float edge;

// Keep comments out of the declaration block above, and keep the word that
// starts each of those declarations out of the prose down here:
// ProgramsUniforms.addProgram parses this file by splitting on ";" and reads
// the third space-separated token of any chunk containing that word.
//
// Exactly one input is ever visible. t in [0, 0.5) plays A leaving, t in
// (0.5, 1] plays B arriving, and B's arrival is the same effect run backwards
// with its motion mirrored (sign s = -1), so a slide keeps travelling the same
// way and a spin keeps turning the same way instead of bouncing back.
//
// p is the progress of the leaving/arriving input: 0 fully shown, 1 gone.
//
// Inputs are expected premultiplied (Image Asset outputs that), so every
// fade below is a plain multiply of all four channels.
//
// Modes:
//   0 shrink    scale down to nothing
//   1 zoom      scale up to infinity, fading out at the end
//   2 fly       A zooms past the camera, B grows from the distance
//   3 slide     leaves the frame along `direction` (degrees)
//   4 spin      shrinks while rotating `turns` times
//   5 flip      squashes horizontally like a card turning edge-on
//   6 pixelate  blocks grow until the image dissolves
//   7 iris      a circle closes on it
//   8 slices    horizontal strips shoot off at different speeds
//   9 blur      blurs out of focus
//  10 chromatic red and blue split apart along `direction`
//  11 glitch    blocks jump around and drop out
//  12 dissolve  eaten away through noise, with a glowing rim
//  13 scanline  old TV turning off: squashed to a line, then a dot
//  14 blinds    vertical strips turn edge-on, left to right
//  15 wipe      a soft edge sweeps across along `direction`
//  16 bounce    shrinks with a small wind-up; B lands with an overshoot
//  17 mosaic    square tiles flip over in a ragged diagonal
//  18 shatter   cracks into triangles that fly apart and spin
//
// `slices` is the strip count for slices and blinds, the row count for
// mosaic.
//
// `edge` is the strength of the white glow in dissolve and scanline.
//
// `mode` drives A leaving. `mode_b` drives B arriving; below 0 it follows
// `mode`, so A can e.g. zoom out while B slides in.

#define PI 3.141592653589793
#define GOLDEN_ANGLE 2.399963229728653
#define BLUR_TAPS 32
#define SHARDS_X 8
#define SHARDS_Y 5

float hash(float n)
{
    return fract(sin(n * 12.9898 + seed * 78.233) * 43758.5453);
}

float valueNoise(vec2 x)
{
    vec2 i = floor(x);
    vec2 f = fract(x);
    f = f * f * (3.0 - 2.0 * f);
    float a = hash(i.x + i.y * 57.0);
    float b = hash(i.x + 1.0 + i.y * 57.0);
    float c = hash(i.x + (i.y + 1.0) * 57.0);
    float d = hash(i.x + 1.0 + (i.y + 1.0) * 57.0);
    return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}

// Three octaves, renormalised to 0..1.
float fbm(vec2 x)
{
    float n = valueNoise(x) * 0.571 + valueNoise(x * 2.03) * 0.286;
    return n + valueNoise(x * 4.01) * 0.143;
}

// Progress of one cell in a staggered sweep: cells with order 0 go first,
// order 1 last; all are done at p = 1 and none has started at p = 0.
float stagger(float p, float order)
{
    float spread = 0.5;
    return clamp(p * (1.0 + spread) - spread * order, 0.0, 1.0);
}

vec4 sampleInside(sampler2D tex, vec2 q)
{
    if (any(lessThan(q, vec2(0.0))) || any(greaterThan(q, vec2(1.0)))) {
        return vec4(0.0);
    }
    // Inputs are FBO textures, which repeat: a linear fetch within half a
    // texel of an edge would blend in the opposite edge and draw a ghost
    // line along the logo's border. Stay half a texel inside.
    vec2 half_texel = 0.5 / vec2(textureSize(tex, 0));
    return texture(tex, clamp(q, half_texel, 1.0 - half_texel));
}

// Leaving input `tex` at progress p, mirrored by s (+1 leaving, -1 arriving).
// `zoom_out` selects, for fly mode, whether this side zooms or shrinks.
vec4 transition(sampler2D tex, vec2 uv, float p, float s, int m, bool zoom_out)
{
    float aspect = iResolution.x / max(iResolution.y, 1.0);
    vec2 c = uv - 0.5;
    float alpha = 1.0;

    if (m == 0 || (m == 2 && !zoom_out)) {
        float k = 1.0 - p;
        if (k <= 1e-4) {
            return vec4(0.0);
        }
        c /= k;
    } else if (m == 1 || m == 2) {
        // Scale 1 / (1 - p): infinite at p = 1. At that point only the centre
        // pixel is left on screen, stretched to fill it, so fade out the tail.
        c *= 1.0 - p;
        alpha *= 1.0 - smoothstep(0.6, 1.0, p);
    } else if (m == 3) {
        float a = radians(direction);
        vec2 dir = vec2(cos(a), sin(a));
        // Normalised so the dominant axis travels exactly one frame: the
        // image is fully out at p = 1 whatever the angle.
        dir /= max(abs(dir.x), abs(dir.y));
        c -= s * dir * p;
    } else if (m == 4) {
        float k = 1.0 - p;
        if (k <= 1e-4) {
            return vec4(0.0);
        }
        float a = -s * p * turns * 2.0 * PI;
        // Rotate in square pixels, not in uv, or the image shears.
        c.x *= aspect;
        c = mat2(cos(a), -sin(a), sin(a), cos(a)) * c;
        c.x /= aspect;
        c /= k;
    } else if (m == 5) {
        float k = cos(p * PI * 0.5);
        if (k <= 1e-4) {
            return vec4(0.0);
        }
        c.x /= k;
    } else if (m == 6) {
        // Block size in pixels grows from 1 to a quarter of the frame height.
        float cell = mix(1.0, iResolution.y * 0.25, p * p);
        vec2 px = (c + 0.5) * iResolution;
        px = (floor(px / cell) + 0.5) * cell;
        c = px / iResolution - 0.5;
        alpha *= 1.0 - smoothstep(0.8, 1.0, p);
    } else if (m == 7) {
        float radius = (1.0 - p) * length(vec2(0.5 * aspect, 0.5));
        float d = length(vec2(c.x * aspect, c.y));
        alpha *= 1.0 - smoothstep(radius - 0.004, radius, d);
    } else if (m == 8) {
        float n = max(floor(slices), 1.0);
        float row = floor(uv.y * n);
        float speed = mix(1.0, 2.5, hash(row));
        float side = hash(row + 17.0) < 0.5 ? -1.0 : 1.0;
        c.x -= s * side * speed * p;
    } else if (m == 9) {
        // Golden-angle disc: evenly spread taps without a visible pattern.
        // Radius up to 8% of the frame height, in square pixels.
        float radius = 0.08 * p;
        vec4 sum = vec4(0.0);
        for (int i = 0; i < BLUR_TAPS; i++) {
            float r = radius * sqrt((float(i) + 0.5) / float(BLUR_TAPS));
            float a = float(i) * GOLDEN_ANGLE;
            vec2 o = r * vec2(cos(a) / aspect, sin(a));
            sum += sampleInside(tex, c + 0.5 + o);
        }
        alpha *= 1.0 - smoothstep(0.6, 1.0, p);
        return sum / float(BLUR_TAPS) * alpha * (1.0 - fade * p);
    } else if (m == 10) {
        float a = radians(direction);
        vec2 o = s * vec2(cos(a) / aspect, sin(a)) * 0.25 * p * p;
        vec4 red = sampleInside(tex, c + 0.5 + o);
        vec4 green = sampleInside(tex, c + 0.5);
        vec4 blue = sampleInside(tex, c + 0.5 - o);
        // Premultiplied, so each channel carries its own coverage; the
        // pixel is as opaque as the most opaque of the three copies.
        vec4 col = vec4(red.r, green.g, blue.b, max(max(red.a, green.a), blue.a));
        alpha *= 1.0 - smoothstep(0.5, 1.0, p);
        return col * alpha * (1.0 - fade * p);
    } else if (m == 11) {
        // Re-rolled 14 times over the transition, so the blocks jump rather
        // than drift. Blocks are about 1/12 of the frame, wider than tall.
        float beat = floor(p * 14.0);
        vec2 block = floor(vec2(uv.x * 8.0, uv.y * 12.0));
        float id = block.x * 31.0 + block.y * 57.0 + beat * 101.0;

        if (hash(id) < p * p) {
            return vec4(0.0);
        }
        if (hash(id + 3.0) < p * 1.5) {
            c.x += s * (hash(id + 7.0) - 0.5) * 0.6 * p;
            c.y += (hash(id + 11.0) - 0.5) * 0.1 * p;
        }
        float split = 0.03 * p * step(0.5, hash(id + 13.0));
        vec4 red = sampleInside(tex, c + 0.5 + vec2(split, 0.0));
        vec4 rest = sampleInside(tex, c + 0.5);
        vec4 col = vec4(red.r, rest.gba);
        col.a = max(col.a, red.a);
        return col * alpha * (1.0 - fade * p);
    } else if (m == 12) {
        vec4 col = sampleInside(tex, c + 0.5);
        // Square cells, about six per frame height.
        float n = fbm(vec2(uv.x * aspect, uv.y) * 6.0 + seed * 7.31);
        // The threshold sweeps from just below 0 to just above 1, so the
        // logo is whole at p = 0 and fully gone at p = 1, rim included.
        float rim = 0.06;
        float th = p * (1.0 + 2.0 * rim) - rim;
        float keep = smoothstep(th, th + 0.01, n);
        float glow = edge * (1.0 - smoothstep(th, th + rim, n)) * col.a;
        col.rgb = mix(col.rgb, vec3(col.a), clamp(glow, 0.0, 1.0));
        return col * keep * (1.0 - fade * p);
    } else if (m == 13) {
        // First 60%: squash to a line. Then: shrink the line to a dot.
        float ky = mix(1.0, 0.004, smoothstep(0.0, 0.6, p));
        float kx = mix(1.0, 0.004, smoothstep(0.6, 0.95, p));
        vec4 col = sampleInside(tex, vec2(c.x / kx, c.y / ky) + 0.5);
        col *= 1.0 - smoothstep(0.5, 0.65, p);
        // The bright line itself, about 2 px thick, as wide as the
        // remaining picture, gone by p = 1 so the swap point stays empty.
        float line = exp(-pow(c.y * iResolution.y / 2.0, 2.0));
        line *= 1.0 - smoothstep(0.5 * kx - 0.01, 0.5 * kx, abs(c.x));
        line *= edge * smoothstep(0.3, 0.6, p) * (1.0 - smoothstep(0.9, 1.0, p));
        col = max(col, vec4(line));
        return col * (1.0 - fade * p);
    } else if (m == 14 || m == 17) {
        // A cell turning about its vertical axis: squashed to cos(angle) of
        // its width and shaded as it turns away from the viewer.
        vec2 cells = m == 14
            ? vec2(max(floor(slices), 1.0), 1.0)
            : vec2(floor(max(floor(slices), 1.0) * aspect + 0.5), max(floor(slices), 1.0));
        vec2 cell = floor(uv * cells);
        vec2 local = fract(uv * cells) - 0.5;

        float order;
        if (m == 14) {
            order = cell.x / max(cells.x - 1.0, 1.0);
        } else {
            float diagonal = (cell.x / cells.x + cell.y / cells.y) * 0.5;
            order = clamp(0.7 * diagonal + 0.3 * hash(cell.x + cell.y * 131.0), 0.0, 1.0);
        }
        // Arriving: the sweep keeps its direction, so B's first cells to
        // settle are the ones A turned first.
        if (s < 0.0) {
            order = 1.0 - order;
        }

        float q = stagger(p, order);
        float k = cos(q * PI * 0.5);
        if (abs(local.x) >= 0.5 * k) {
            return vec4(0.0);
        }
        vec2 src = (cell + 0.5 + vec2(local.x / k, local.y)) / cells;
        vec4 col = sampleInside(tex, src);
        col.rgb *= mix(1.0, 0.55, q);
        return col * (1.0 - fade * p);
    } else if (m == 15) {
        float a = radians(direction);
        vec2 dir = vec2(cos(a), sin(a));
        // Position along the sweep, in square units, and the half extent of
        // the frame along it, so the edge enters and leaves exactly.
        float pos = dot(vec2(c.x * aspect, c.y), dir);
        float extent = 0.5 * (abs(dir.x) * aspect + abs(dir.y));
        float soft = 0.08;
        float keep;
        if (s > 0.0) {
            float line = mix(-extent - soft, extent, p);
            keep = smoothstep(line, line + soft, pos);
        } else {
            float line = mix(extent + soft, -extent, p);
            keep = 1.0 - smoothstep(line - soft, line, pos);
        }
        return sampleInside(tex, c + 0.5) * keep * (1.0 - fade * p);
    } else if (m == 16) {
        // easeInBack: dips below 0 first, so leaving starts with a small
        // wind-up; played backwards for B it overshoots and settles.
        float c1 = 1.70158;
        float back = (c1 + 1.0) * p * p * p - c1 * p * p;
        float k = 1.0 - back;
        if (k <= 1e-4) {
            return vec4(0.0);
        }
        c /= k;
    } else if (m == 18) {
        vec2 cells = vec2(SHARDS_X, SHARDS_Y);
        vec2 pixel = vec2(uv.x * aspect, uv.y);
        float fly = p * p;
        vec4 col = vec4(0.0);

        // Every shard is tested: they fly arbitrarily far, so a pixel cannot
        // know its neighbours in advance. 80 tests, cheap on a GPU.
        for (int y = 0; y < SHARDS_Y; y++) {
            for (int x = 0; x < SHARDS_X; x++) {
                for (int h = 0; h < 2; h++) {
                    vec2 cell = vec2(float(x), float(y));
                    float id = cell.x + cell.y * 17.0 + float(h) * 0.37 + 1.0;

                    // Each square is two triangles split along its diagonal;
                    // h = 0 is the lower-right one.
                    vec2 middle = (cell + (h == 0 ? vec2(2.0, 1.0) : vec2(1.0, 2.0)) / 3.0) / cells;
                    middle.x *= aspect;

                    vec2 away = middle - vec2(0.5 * aspect, 0.5);
                    vec2 heading = normalize(away + 1e-3) + (vec2(hash(id * 3.1), hash(id * 7.7)) - 0.5);
                    vec2 offset = heading * fly * mix(0.8, 1.6, hash(id * 1.3));
                    offset.y -= 0.5 * fly;
                    float angle = s * (hash(id * 5.3) - 0.5) * 6.0 * p;
                    float size = 1.0 - 0.4 * p;

                    // Back from where the shard is now to where it came from.
                    vec2 rel = (pixel - middle - offset) / size;
                    float ca = cos(-angle);
                    float sa = sin(-angle);
                    vec2 origin = middle + mat2(ca, sa, -sa, ca) * rel;
                    vec2 src = vec2(origin.x / aspect, origin.y);

                    vec2 local = src * cells - cell;
                    if (any(lessThan(local, vec2(0.0))) || any(greaterThanEqual(local, vec2(1.0)))) {
                        continue;
                    }
                    if ((local.x > local.y) != (h == 0)) {
                        continue;
                    }
                    col += sampleInside(tex, src) * (1.0 - col.a);
                }
            }
        }
        return col * (1.0 - smoothstep(0.7, 1.0, p)) * (1.0 - fade * p);
    }

    vec4 col = sampleInside(tex, c + 0.5);
    return col * alpha * (1.0 - fade * p);
}

void main()
{
    vec2 uv = gl_FragCoord.xy / iResolution.xy;
    int m = int(floor(mode + 0.5));

    float tt = clamp(t, 0.0, 1.0);
    // Nothing is shown for `gap` of the t range around the swap point.
    float half_span = max(0.5 - 0.5 * clamp(gap, 0.0, 0.9), 1e-4);

    bool leaving = tt < 0.5;
    float p = leaving ? tt / half_span : (1.0 - tt) / half_span;
    p = clamp(p, 0.0, 1.0);
    // ease 0 is linear, 1 is smoothstep.
    p = mix(p, p * p * (3.0 - 2.0 * p), clamp(ease, 0.0, 1.0));

    if (leaving) {
        fragColor = transition(iChannel0, uv, p, 1.0, m, true);
    } else {
        int mb = mode_b < -0.5 ? m : int(floor(mode_b + 0.5));
        fragColor = transition(iChannel1, uv, p, -1.0, mb, false);
    }
}
