#version 300 es
precision highp float;

in vec2 vTexCoords;
out vec4 fragColor;

uniform sampler2D hdrScene;
uniform vec2 sourceTexelSize;
uniform float threshold;
uniform float knee;

vec3 boxSample(sampler2D tex, vec2 uv, vec2 texelSize) {
    vec4 off = texelSize.xyxy * vec4(-1.0, -1.0, 1.0, 1.0);

    vec3 result;
    result  = texture(tex, uv + off.xy).rgb;
    result += texture(tex, uv + off.zy).rgb;
    result += texture(tex, uv + off.xw).rgb;
    result += texture(tex, uv + off.zw).rgb;

    return result * 0.25;
}

void main() {
    vec2 uv = vec2(vTexCoords.x, vTexCoords.y);
    vec3 hdr = boxSample(hdrScene, uv, sourceTexelSize).rgb;

    vec3 soft = clamp(hdr - vec3(threshold - knee), vec3(0.0), vec3(2.0 * knee));
    soft = (soft * soft) / vec3(4.0 * knee + 1e-5);
    
    vec3 bright = max(soft, hdr - vec3(threshold));
    fragColor = vec4(bright, 1.0);
}
