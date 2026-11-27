#version 330 core
layout (location=0) out vec4 fragColor;

uniform vec2 iResolution;
uniform sampler2D image;
uniform vec2 image_size;
uniform float opacity;
uniform float scale;
uniform float offset_x;
uniform float offset_y;

// Keep comments out of the declaration block above, and keep the word that
// starts each of those declarations out of the prose down here:
// ProgramsUniforms.addProgram parses this file by splitting on ";" and reads
// the third space-separated token of any chunk containing that word.
//
// The texture holds PREMULTIPLIED alpha (rgb already multiplied by a). Linear
// and mipmap filtering are only correct on premultiplied data -- on straight
// alpha the invisible colour of transparent pixels bleeds into the edges as a
// dark or coloured fringe. It also means the output reads correctly in nodes
// that ignore alpha: transparent areas are black, not the PNG's hidden colour.
//
// The image is fitted inside the frame keeping its aspect ratio ("contain");
// everything outside it is transparent black.

void main()
{
    vec2 uv = gl_FragCoord.xy / iResolution.xy;

    float frame_aspect = iResolution.x / max(iResolution.y, 1.0);
    float image_aspect = image_size.x / max(image_size.y, 1.0);

    vec2 fit = image_aspect > frame_aspect
        ? vec2(1.0, frame_aspect / image_aspect)
        : vec2(image_aspect / frame_aspect, 1.0);

    vec2 p = (uv - 0.5 - vec2(offset_x, offset_y)) / (fit * max(scale, 1e-3)) + 0.5;

    if (any(lessThan(p, vec2(0.0))) || any(greaterThan(p, vec2(1.0)))) {
        fragColor = vec4(0.0);
        return;
    }

    // Scaling a premultiplied colour by opacity scales rgb and alpha together,
    // which is exactly a fade.
    fragColor = texture(image, p) * clamp(opacity, 0.0, 1.0);
}
