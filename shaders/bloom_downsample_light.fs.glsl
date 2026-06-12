#version 300 es
precision highp float;

in vec2 vTexCoords;
out vec4 fragColor;

uniform sampler2D sourceTex;
uniform vec2 sourceTexelSize;

void main() {
    vec2 uv = vTexCoords;
    vec4 off = sourceTexelSize.xyxy * vec4(-1.0, 0, 1.0, 0);

    vec3 result;
    result  = texture(sourceTex, uv + off.xy).rgb;
    result += texture(sourceTex, uv + off.zy).rgb;
    result += texture(sourceTex, uv + off.yx).rgb;
    result += texture(sourceTex, uv + off.yz).rgb;

    fragColor = vec4(result * 0.25, 1.0);
}
