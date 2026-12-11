from app.modules.domain.image_limits import project_image_urls


def test_comparison_replacement_counts_used_images_not_stale_presentation_descriptors():
    block = {
        "type": "beforeAfter",
        "variant": "BAE1-Slider-Classic",
        "props": {"beforeImage": "/assets/new-before.webp", "afterImage": "/assets/after.webp"},
        "settings": {
            "mediaPresentation": {
                "beforeImage": {
                    "url": "/assets/old-before.webp",
                    "variants": {
                        "display": {"url": "/assets/old-before.webp"},
                        "medium": {"url": "/assets/old-before-medium.webp"},
                    },
                }
            }
        },
    }
    assert project_image_urls({"blocks": [block]}) == {"/assets/new-before.webp", "/assets/after.webp"}
    block["props"]["beforeImage"] = ""
    assert project_image_urls({"blocks": [block]}) == {"/assets/after.webp"}
    block["props"]["independentImage"] = "/assets/other.webp"
    assert len(project_image_urls({"blocks": [block]})) == 2
