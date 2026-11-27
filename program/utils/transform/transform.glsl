#version 330 core
layout (location=0) out vec4 fragColor;

uniform vec2 iResolution;
uniform sampler2D iChannel0;
uniform float offset_x;
uniform float offset_y;
uniform float zoom;
uniform float rotate;
uniform float pivot_x;
uniform float pivot_y;
uniform float wrap;

// Keep comments out of the declaration block above, and keep the word that
// starts each of those declarations out of the prose down here:
// ProgramsUniforms.addProgram parses this file by splitting on ";" and reads
// the third space-separated token of any chunk containing that word.
//
// Moves the picture, it does not move the camera: offset_x 0.25 shifts the
// image a quarter frame to the right, zoom 2 makes it twice as big.
// Zoom and rotation happen around the pivot, in frame units (0.5 = centre).
// Rotation is in degrees, counter-clockwise, in square pixels so the image
// does not shear on a wide frame.
//
// wrap: 0 transparent outside the image, 1 repeat, 2 mirror.
// Alpha is passed through untouched.

void main()
{
    vec2 uv = gl_FragCoord.xy / iResolution.xy;
    float aspect = iResolution.x / max(iResolution.y, 1.0);
    vec2 pivot = vec2(pivot_x, pivot_y);

    // Inverse of: scale and rotate around the pivot, then translate.
    vec2 p = uv - vec2(offset_x, offset_y) - pivot;
    p.x *= aspect;
    float a = -radians(rotate);
    p = mat2(cos(a), sin(a), -sin(a), cos(a)) * p;
    p.x /= aspect;
    p = p / max(abs(zoom), 1e-4) * sign(zoom + 1e-9) + pivot;

    int mode = int(floor(wrap + 0.5));
    if (mode == 1) {
        // Repeat keeps the input's own wrapping: blending across the edge is
        // exactly what makes the tiles seamless.
        fragColor = texture(iChannel0, fract(p));
        return;
    }
    if (mode == 2) {
        p = 1.0 - abs(mod(p, 2.0) - 1.0);
    } else if (any(lessThan(p, vec2(0.0))) || any(greaterThan(p, vec2(1.0)))) {
        fragColor = vec4(0.0);
        return;
    }

    // The input is an FBO texture, which repeats: a linear fetch within half
    // a texel of an edge would blend in the opposite edge and draw a ghost
    // line along the image border. Stay half a texel inside.
    vec2 half_texel = 0.5 / vec2(textureSize(iChannel0, 0));
    fragColor = texture(iChannel0, clamp(p, half_texel, 1.0 - half_texel));
}
