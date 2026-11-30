#version 330 core
layout (location=0) out vec4 fragColor;

uniform float iTime;
uniform vec2 iResolution;
uniform sampler2D iChannel0;
uniform float static_time_offset;
// Cosine palette, set from the node window's Palette tab (see palette.py).
uniform vec3 palette_a;
uniform vec3 palette_b;
uniform vec3 palette_c;
uniform vec3 palette_d;
uniform float hue_shift;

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

// Pass B: colour each terrace from a palette, bump-light it from the smooth height.
// The drawn figures run the same colour animation static_time_offset seconds
// ahead, blended in by Buffer A's static weight.

#define T(p) pow(texture(iChannel0, p).a, 2.)

vec3 palette(float t){
    vec3 col = palette_a + palette_b*cos(6.28318*(palette_c*t + palette_d*.1));
    if (hue_shift != 0.){
        // Rotate around the grey axis: shifts hue, keeps brightness.
        float angle = radians(hue_shift);
        vec3 k = vec3(0.57735026919);
        col = col*cos(angle) + cross(k, col)*sin(angle)
            + k*dot(k, col)*(1. - cos(angle));
    }
    return col;
}

vec3 calcNormal(vec2 p) {
    return normalize(vec3(
        T(p - vec2(.5, .0)/iResolution.x) - T(p + vec2(.5, .0)/iResolution.x),
        T(p - vec2(.0, .5)/iResolution.y) - T(p + vec2(.0, .5)/iResolution.y),
        1.));
}

vec3 terraceColor(float idx, float t){
    return palette(hash(idx)*10. + t*.1)
         * (.4 + .6*pow(noise1(cos(idx*1. - .3*t) + t*.1), 4.))*4.;
}

void main()
{
    vec2 uv = gl_FragCoord.xy/iResolution.xy;
    vec3 info = texture(iChannel0, uv).rgb;
    float idx = info.y;
    float static_weight = info.z;

    vec3 col = terraceColor(idx, iTime);
    if (static_weight > 0.)
        col = mix(col, terraceColor(idx, iTime + static_time_offset), static_weight);

    vec3 sn = calcNormal(uv);
    vec3 sp = vec3(uv, idx);
    vec3 lp = vec3(-.5, -.5, -1.);
    vec3 ld = lp - sp;
    float lDist = max(length(ld), 0.001);
    ld /= lDist;
    float atten = 1./(1.0 + lDist*lDist*0.2);

    float diff = max(dot(-sn, ld), 0.);
    vec3 ldf = vec3(-ld.xy, ld.z);
    float fresnel = pow(1. + dot(sn, ldf), 5.);

    col = atten*col*vec3(diff + fresnel);
    fragColor = vec4(col, 1.);
}
