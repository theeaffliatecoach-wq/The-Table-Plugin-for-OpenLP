/*
 * The Table preview search highlighter.
 * Wraps Display.setTextSlides without modifying OpenLP core resources.
 */
(function (window, document) {
    "use strict";

    var API_NAME = "TheTableSearchHighlight";
    var BLOCK_ELEMENTS = {
        ADDRESS: true,
        ARTICLE: true,
        ASIDE: true,
        BLOCKQUOTE: true,
        DD: true,
        DIV: true,
        DL: true,
        DT: true,
        FIELDSET: true,
        FIGCAPTION: true,
        FIGURE: true,
        FOOTER: true,
        FORM: true,
        H1: true,
        H2: true,
        H3: true,
        H4: true,
        H5: true,
        H6: true,
        HEADER: true,
        HR: true,
        LI: true,
        MAIN: true,
        NAV: true,
        OL: true,
        P: true,
        PRE: true,
        SECTION: true,
        TABLE: true,
        TBODY: true,
        TD: true,
        TFOOT: true,
        TH: true,
        THEAD: true,
        TR: true,
        UL: true
    };

    if (window[API_NAME]) {
        return;
    }

    function normalizeCharacter(character) {
        return character.normalize("NFKD")
            .toLowerCase()
            .replace(/\u00df/g, "ss")
            .replace(/\u03c2/g, "\u03c3")
            .replace(/[\u0300-\u036f]/g, "");
    }

    function normalizeQuery(text) {
        var output = "";

        Array.from(text).forEach(function (character) {
            var decomposed = normalizeCharacter(character);

            Array.from(decomposed).forEach(function (part) {
                if (/[\p{L}\p{N}]/u.test(part)) {
                    output += part;
                } else if (output && output.charAt(output.length - 1) !== " ") {
                    output += " ";
                }
            });
        });

        return output.trim();
    }

    function collectTextNodes(element) {
        var runs = [];
        var currentRun = [];

        function flushRun() {
            if (currentRun.length) {
                runs.push(currentRun);
                currentRun = [];
            }
        }

        function visit(node) {
            if (node.nodeType === Node.TEXT_NODE) {
                if (node.nodeValue) {
                    currentRun.push(node);
                }
                return;
            }

            if (node.nodeType !== Node.ELEMENT_NODE) {
                return;
            }

            var tagName = node.tagName;

            if (
                tagName === "SCRIPT" ||
                tagName === "STYLE" ||
                tagName === "MARK"
            ) {
                return;
            }

            if (tagName === "BR" || tagName === "HR") {
                flushRun();
                return;
            }

            var isBlock = Boolean(BLOCK_ELEMENTS[tagName]);

            if (isBlock) {
                flushRun();
            }

            Array.from(node.childNodes).forEach(visit);

            if (isBlock) {
                flushRun();
            }
        }

        visit(element);
        flushRun();

        return runs;
    }

    function normalizeRun(nodes) {
        var output = "";
        var mapping = [];

        nodes.forEach(function (node) {
            var sourceOffset = 0;

            Array.from(node.nodeValue).forEach(function (character) {
                var sourceStart = sourceOffset;
                var sourceEnd = sourceStart + character.length;
                sourceOffset = sourceEnd;

                var decomposed = normalizeCharacter(character);

                Array.from(decomposed).forEach(function (part) {
                    if (/[\p{L}\p{N}]/u.test(part)) {
                        output += part;

                        for (var index = 0; index < part.length; index += 1) {
                            mapping.push({
                                node: node,
                                start: sourceStart,
                                end: sourceEnd
                            });
                        }
                    } else if (
                        output &&
                        output.charAt(output.length - 1) !== " "
                    ) {
                        output += " ";
                        mapping.push({
                            node: node,
                            start: sourceStart,
                            end: sourceEnd
                        });
                    }
                });
            });
        });

        return {
            text: output,
            mapping: mapping
        };
    }

    function addNodeRange(ranges, node, start, end) {
        var nodeRanges = ranges.filter(function (entry) {
            return entry.node === node;
        })[0];

        if (!nodeRanges) {
            nodeRanges = {
                node: node,
                ranges: []
            };
            ranges.push(nodeRanges);
        }

        nodeRanges.ranges.push({
            start: start,
            end: end
        });
    }

    function findRanges(nodes, terms) {
        var normalized = normalizeRun(nodes);
        var ranges = [];

        terms.forEach(function (term) {
            var offset = 0;

            while (offset < normalized.text.length) {
                var match = normalized.text.indexOf(term, offset);

                if (match === -1) {
                    break;
                }

                var last = match + term.length - 1;
                var firstMapping = normalized.mapping[match];
                var lastMapping = normalized.mapping[last];

                if (firstMapping && lastMapping) {
                    var activeNode = null;
                    var activeStart = 0;
                    var activeEnd = 0;

                    for (var index = match; index <= last; index += 1) {
                        var mapping = normalized.mapping[index];

                        if (mapping.node !== activeNode) {
                            if (activeNode) {
                                addNodeRange(
                                    ranges,
                                    activeNode,
                                    activeStart,
                                    activeEnd
                                );
                            }

                            activeNode = mapping.node;
                            activeStart = mapping.start;
                            activeEnd = mapping.end;
                        } else {
                            activeStart = Math.min(activeStart, mapping.start);
                            activeEnd = Math.max(activeEnd, mapping.end);
                        }
                    }

                    if (activeNode) {
                        addNodeRange(
                            ranges,
                            activeNode,
                            activeStart,
                            activeEnd
                        );
                    }
                }

                offset = match + 1;
            }
        });

        return ranges;
    }

    function wrapNodeRanges(entry) {
        var node = entry.node;

        if (!node.parentNode || !node.nodeValue) {
            return;
        }

        var original = node.nodeValue;
        var sorted = entry.ranges.sort(function (a, b) {
            return a.start - b.start || a.end - b.end;
        });
        var merged = [];

        sorted.forEach(function (range) {
            var previous = merged[merged.length - 1];

            if (previous && range.start <= previous.end) {
                previous.end = Math.max(previous.end, range.end);
            } else {
                merged.push({
                    start: range.start,
                    end: range.end
                });
            }
        });

        var fragment = document.createDocumentFragment();
        var cursor = 0;

        merged.forEach(function (range) {
            if (range.start > cursor) {
                fragment.appendChild(
                    document.createTextNode(original.slice(cursor, range.start))
                );
            }

            var mark = document.createElement("mark");
            mark.className = "custom-search-highlight";
            mark.textContent = original.slice(range.start, range.end);
            fragment.appendChild(mark);

            cursor = range.end;
        });

        if (cursor < original.length) {
            fragment.appendChild(
                document.createTextNode(original.slice(cursor))
            );
        }

        node.parentNode.replaceChild(fragment, node);
    }

    function highlight(element, query) {
        var terms = Array.from(new Set(
            normalizeQuery(query).split(/\s+/).filter(Boolean)
        ));

        if (!terms.length) {
            return;
        }

        collectTextNodes(element).forEach(function (nodes) {
            findRanges(nodes, terms).forEach(wrapNodeRanges);
        });
    }

    var activeQuery = null;

    function setQuery(query) {
        activeQuery = typeof query === "string" ? query : null;
        return Boolean(activeQuery);
    }

    function install() {
        if (
            !window.Display ||
            typeof window.Display.setTextSlides !== "function"
        ) {
            return false;
        }

        if (window.Display.setTextSlides.__theTableWrapped) {
            return true;
        }

        var original = window.Display.setTextSlides;

        function wrappedSetTextSlides(slides, query) {
            original.apply(this, arguments);

            var searchQuery = query || activeQuery;
            activeQuery = null;
            if (!searchQuery || !window.Display._slidesContainer) {
                return;
            }

            var renderedSlides =
                window.Display._slidesContainer.querySelectorAll(
                    "section.text-slides > section"
                );

            renderedSlides.forEach(function (slide) {
                if (slide.querySelector("mark.custom-search-highlight")) {
                    return;
                }

                highlight(slide, searchQuery);
            });
        }

        wrappedSetTextSlides.__theTableWrapped = true;
        window.Display.setTextSlides = wrappedSetTextSlides;

        return true;
    }

    window[API_NAME] = {
        install: install,
        setQuery: setQuery,
        highlight: highlight,
        normalize: normalizeQuery
    };

    install();
}(window, document));
