#version 330 core
layout (location=0) out vec4 fragColor;

uniform float iTime;
uniform vec2 iResolution;
uniform sampler2D static_sdf;
uniform float static_mode;
uniform float static_smooth;
uniform float shape_count;
uniform float static_color_blend;
uniform float static_priority;
uniform float terrace_min;
uniform float terrace_max;
uniform float wander;
uniform float wander_speed;

vec2 hash22(vec2 p){
    return fract(sin(vec2(dot(p, vec2(178.357, 37.456)),
                          dot(p, vec2(54.678, 87.3965)))) * vec2(36.5657, 25.689));
}
float hash(float d){
    return fract(sin(d*21.45879)*14564.57);
}
float noise1(float p){
    float idx = floor(p);
    float f = fract(p);
    f = f*f*3.-2.*f*f*f;
    return mix(hash(idx), hash(idx+1.), f);
}
float noise(vec2 p){
    vec2 idx = floor(p);
    vec2 f = fract(p);
    f = f*f*3.-2.*f*f*f;
    float h00 = hash22(idx).x;
    float h01 = hash22(idx+vec2(0.,1.)).x;
    float h10 = hash22(idx+vec2(1.,0.)).x;
    float h11 = hash22(idx+vec2(1.,1.)).x;
    return mix(mix(h00, h01, f.y), mix(h10, h11, f.y), f.x);
}
float PeriodicNoise(float t, vec2 seed){
    t = t*3.14159;
    return noise(vec2(cos(t), sin(t)) + seed);
}

// Pass A: smooth union of drifting squircles and drawn figures, quantised
// into terraces.
// Output: (distance, terrace index + 1, static weight, smooth terrace height)
// The static weight is how much the drawn figures' distance field dominates
// here: 0 moving shapes, 1 figures. Pass B uses it to blend their colours.

float sdBox(in vec2 p, float r, float t)
{
    float M = 6. + 4.*cos(iTime*.05 + t*2.*3.14);
    return pow(pow(abs(p.x), M) + pow(abs(p.y), M), 1./M) - r - .1;
}

float smoothmin(float d1, float d2, float k)
{
    float h = clamp(0.5 + 0.5*(d2-d1)/k, 0.0, 1.0);
    return mix(d2, d1, h) - k*h*(1.0-h);
}

// Upper bound of shape_count; the loop needs a constant.
#define MAX_SHAPES 32
// "No shape here": far enough that smoothmin ignores it.
#define FAR 1e3
// A shape fading out is pushed this far inside out, i.e. shrunk to nothing.
#define FADE 3.

// Where a shape sits on screen, in map() units. The original motion puts the
// offset pB inside the shape's spinning frame, so shapes orbit the centre
// locked to their spin, on a diagonal spoke through it, along looping paths.
// wander crossfades to a free centre: independent, non-looping noise per shape
// and axis, spread over the whole frame. scale is the shape's 1. or 1.5.
vec2 wanderCentre(float id, float scale, vec2 pB, mat2 rB){
    // scale*uv*rB - pB == scale*(uv - c)*rB  for  c = pB/scale * inverse(rB)
    vec2 original = pB/scale*transpose(rB);

    float t = iTime*wander_speed*(.6 + .8*hash(id*3.17 + 5.));
    vec2 n = vec2(noise(vec2(t, id*37.13 + 11.)), noise(vec2(t + 71., id*-19.71 + 53.)));
    // Value noise crowds the middle; a gentle sine spreads it to the edges.
    vec2 free = sin((n - .5)*3.14159);
    vec2 half_frame = vec2(3.5*iResolution.x/iResolution.y, 3.5)*.9;
    return mix(original, free*half_frame, wander);
}

// shape_count squircles; the default 16 is the original shader. A fractional
// count shrinks the last shape in or out, so the count can be animated.
//
// Kept in the original's shape (first squircle outside the loop, float
// counter): each id is hashed from the previous one, a chaotic chain in which
// a compiler rounding differently changes every later shape.
float map(vec2 uv){
    float id = 2.*(hash(-1.)-.5);
    float PN = PeriodicNoise(iTime*(hash(id)-.5)*2., vec2(id, id)+150.);
    vec2 pB = vec2(PeriodicNoise(iTime*id*.1, vec2(id, id)),
                   PeriodicNoise(iTime*id*.1 + 17., vec2(id, id)))*3.*(PN-.5)*2.;
    float a = iTime*.2;
    mat2 rB = mat2(cos(a), sin(a), -sin(a), cos(a));
    float d = sdBox(uv*rB - pB, .5, id) + (1. - clamp(shape_count, 0., 1.))*FADE;
    if (wander > 0.)
        d = sdBox((uv - wanderCentre(id, 1., pB, rB))*rB, .5, id)
          + (1. - clamp(shape_count, 0., 1.))*FADE;
    if (shape_count <= 0.) return FAR;

    for (float i = 0.; i < float(MAX_SHAPES - 1); i++){
        float w = clamp(shape_count - 1. - i, 0., 1.);
        if (w <= 0.) break;
        id = 2.*(hash(id)-.5);
        PN = PeriodicNoise(iTime*(hash(id)-.5)*.1, vec2(id, id)+150.);
        pB = vec2(PeriodicNoise(iTime*id*.01, vec2(id, id)),
                  PeriodicNoise(iTime*id*.1 + 17., vec2(id, id)))*7.*(PN-.5)*4.;
        a = iTime*.1*(exp(id))*id;
        rB = mat2(cos(a), sin(a), -sin(a), cos(a));
        float di = sdBox(1.5*uv*rB - pB, .5*(.5+.5*sin(id*iTime*.5 + id + iTime*.5)), id);
        if (wander > 0.)
            di = sdBox(1.5*(uv - wanderCentre(id, 1.5, pB, rB))*rB,
                       .5*(.5+.5*sin(id*iTime*.5 + id + iTime*.5)), id);
        d = smoothmin(d, di + (1. - w)*FADE, .2);
    }
    return d;
}

float smooth_floor(float x){
    float m = fract(x);
    return floor(x) + (pow(m, 20.) - pow(1.-m, 20.))/2.;
}

void main()
{
    vec2 uv = (gl_FragCoord.xy - .5*iResolution.xy)/iResolution.y;
    float d = map(uv*7.);

    // Figures drawn in the node's editor: a fixed distance field, blended with
    // the moving squircles so they flow into (merge) or out of (carve) them.
    float ds = texture(static_sdf, gl_FragCoord.xy/iResolution.xy).r;
    float cb = max(static_color_blend, 1e-4);
    float priority = clamp(static_priority, 0., 1.);

    // Priority keeps the figures' outline: the blend width shrinks to a
    // narrow fillet at the figure's edge and is full again k away from it,
    // so the moving shape melts into the figure rather than both bulging.
    float k = max(static_smooth, 1e-4);
    float edge = mix(.15, 1., smoothstep(0., k, abs(ds)));
    k = max(k*mix(1., edge, priority), 1e-4);

    // Colour: the even blend compares the two distance fields; the figure's
    // own field instead claims everything inside and around it, even where
    // a moving shape overlaps it. Priority mixes the two.
    float own = 1. - smoothstep(0., cb, ds);
    float static_weight;
    if (static_mode < .5){
        static_weight = clamp(.5 + .5*(d - ds)/cb, 0., 1.);
        d = smoothmin(d, ds, k);
    } else {
        // Carving, the figures win where their inside (-ds) is the larger.
        static_weight = clamp(.5 + .5*(-ds - d)/cb, 0., 1.);
        d = -smoothmin(-d, ds, k);
    }
    static_weight = mix(static_weight, max(static_weight, own), priority);
    // Terrace rings per unit of distance, breathing between terrace_min and
    // terrace_max; written as centre + half-range so the defaults (1, 5) give
    // the original 3. + 2.*cos(...) to the bit.
    float X = (terrace_max + terrace_min)*.5 + (terrace_max - terrace_min)*.5*cos(iTime*.17);
    X = max(X, .05);
    float idx = floor(d*X);
    if (d < .0){ d = .0; idx = -1.; }
    float smth_idx = smooth_floor(d*X + 4.);
    fragColor = vec4(d, idx+1., static_weight, smth_idx);
}
