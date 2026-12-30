from vtk import vtkErrorCode


class InspectionFailure(RuntimeError):
    """Unexpected native API or environment failure."""


class CandidateDecodeError(Exception):
    """Native reader rejected the submitted file."""


def load_native(operation, *args, **kwargs):
    try:
        result = operation(*args, **kwargs)
    except ValueError as error:
        raise CandidateDecodeError(f"Native reader rejected data: {error}") from error
    except RuntimeError as error:
        # Slicer loadNodeFromFile raises this on a reader rejection. Unexpected
        # runtime failures must still terminate verification.
        if str(error).lower().startswith("failed to load"):
            raise CandidateDecodeError(str(error)) from error
        raise InspectionFailure(f"Native inspection failed: {error}") from error
    except Exception as error:
        raise InspectionFailure(f"Native inspection failed: {error}") from error
    if result is None or result is False:
        raise CandidateDecodeError("Native reader returned no result")
    return result


def read_polydata(reader, annotate_callback=lambda callback: callback):
    errors = []

    def record_error(caller, event, message=None):
        errors.append(str(message) if message is not None else event)

    observer = reader.AddObserver("ErrorEvent", annotate_callback(record_error))
    try:
        try:
            reader.Update()
        except ValueError as error:
            raise CandidateDecodeError(f"VTK reader rejected data: {error}") from error
        except Exception as error:
            raise InspectionFailure(f"VTK reader failed: {error}") from error
        code = reader.GetErrorCode()
        if errors or code:
            diagnostic = f"VTK reader reported error code {code}, events {errors}; see native log"
            # Short XML arrays can emit ErrorEvent with NoError or UnknownError.
            # Keep file access, resource and unexplained status codes fatal.
            if (code in (vtkErrorCode.UnrecognizedFileTypeError, vtkErrorCode.PrematureEndOfFileError,
                         vtkErrorCode.FileFormatError)
                    or (errors and code in (vtkErrorCode.NoError, vtkErrorCode.UnknownError))):
                raise CandidateDecodeError(diagnostic)
            raise InspectionFailure(diagnostic)
        return reader.GetOutput()
    finally:
        reader.RemoveObserver(observer)
