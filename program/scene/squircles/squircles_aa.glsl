#version 330 core
layout (location=0) out vec4 fragColor;

uniform vec2 iResolution;
uniform sampler2D iChannel0;

// Pass C: cheap 3-tap anti-aliasing.
void main()
{
    vec2 uv = gl_FragCoord.xy/iResolution.xy;
    vec3 res = texture(iChannel0, uv).rgb;
    vec3 dX = texture(iChannel0, uv + vec2(1., .0)/iResolution.x).rgb;
    vec3 dY = texture(iChannel0, uv + vec2(.0, 1.)/iResolution.y).rgb;
    // Shadertoy displays through an 8-bit canvas; clamp so downstream nodes
    // see the same range instead of the negative/HDR values of Buffer B.
    fragColor = vec4(clamp((res + dX + dY)/3., 0., 1.), 1.);
}
